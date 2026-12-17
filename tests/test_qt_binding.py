"""화면 라이브러리를 한 곳(`smvwp.qt`)에서 고른다 - PyQt5 또는 PySide6 (2026-12-11 사용자 "pyside6 도 전환시켜").

- 고르는 법: `STORAGE_MANAGER_QT` (환경변수 -> `~/.storage_manager_vwp/env`), 기본 auto = PyQt5 먼저
  (2026-12-17 밤 사용자 "기본은 다시 qt5 로 돌리고 내가 PySide6 로 setenv 하면서 테스트할게").
- PySide6 에서 이름이 다른 것(`pyqtSignal`, `QtWidgets.QAction`, `sip.isdeleted`)을 여기서 맞춘다.
- 화면 코드와 시험은 PyQt5 를 직접 가져오지 않는다 - 한 곳이라도 남으면 PySide6 장비에서 그 창만 죽는다.
"""

import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import diagnostics, qt
from smvwp.qt import sip as qt_sip

ROOT = Path(__file__).resolve().parent.parent


def fake_binding(name, **modules):
    """sys.modules 에 넣을 가짜 바인딩 - {이름: 모듈}."""

    made = {name: types.ModuleType(name)}
    made[name].__version__ = "6.9.3"
    for sub, attrs in modules.items():
        module = types.ModuleType(f"{name}.{sub}")
        for key, value in attrs.items():
            setattr(module, key, value)
        made[f"{name}.{sub}"] = module
    return made


NOWHERE = Path(tempfile.gettempdir()) / "smvwp 없는 집"     # env 파일이 없는 집 - 개발 PC 의 설정을 안 읽는다


class ChooseTests(unittest.TestCase):
    def test_auto_takes_pyqt5_first_then_pyside6(self):
        """2026-12-17 밤 - 낮에 PySide6 먼저로 바꿨다가 되돌림. PySide6 는 사람이 setenv 로 고를 때만."""

        both = {"PyQt5", "PySide6"}.__contains__
        self.assertEqual(qt.choose({}, NOWHERE, present=both), qt.PYQT5)
        self.assertEqual(qt.choose({}, NOWHERE, present={"PySide6"}.__contains__), qt.PYSIDE6)
        self.assertEqual(qt.choose({qt.ENV: "pyside6"}, NOWHERE, present=both), qt.PYSIDE6)
        self.assertIsNone(qt.choose({}, NOWHERE, present=lambda name: False))

    def test_a_named_choice_is_kept_even_when_missing(self):
        """고른 것이 없으면 가져올 때 ImportError - 다른 것으로 몰래 넘어가지 않는다."""

        nothing = (lambda name: False)
        self.assertEqual(qt.choose({qt.ENV: "pyside6"}, NOWHERE, present=nothing), qt.PYSIDE6)
        self.assertEqual(qt.choose({qt.ENV: " PyQt5 "}, NOWHERE, present=nothing), qt.PYQT5)
        self.assertEqual(qt.wanted({qt.ENV: "qt7"}, home=NOWHERE), "auto")

    def test_the_env_file_is_read_when_the_variable_is_not_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = home / ".storage_manager_vwp" / "env"
            env.parent.mkdir()
            env.write_text("# 내 설정\nSTORAGE_MANAGER_THEME=dark\nexport STORAGE_MANAGER_QT='pyside6'\n",
                           encoding="utf-8")
            self.assertEqual(qt.wanted({}, home=home), "pyside6")
            self.assertEqual(qt.wanted({qt.ENV: "pyqt5"}, home=home), "pyqt5")   # 환경변수가 먼저
            env.write_text("#STORAGE_MANAGER_QT=pyside6\n", encoding="utf-8")
            self.assertEqual(qt.wanted({}, home=home), "auto")


class SettleTests(unittest.TestCase):
    """창을 띄우기 직전 - auto 가 고른 PySide6 창이 이 장비에서 안 뜨면 PyQt5 로 (`qt.settle`)."""

    BOTH = staticmethod({"PyQt5", "PySide6"}.__contains__)

    def setUp(self):
        patcher = patch.object(qt, "BINDING", qt.PYSIDE6)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 이 시험 프로세스가 PySide6 로 돈다면 그 모듈이 이미 올라 있다 - 잠시 뺀다 (끝나면 그대로)
        loaded = patch.dict(sys.modules)
        loaded.start()
        self.addCleanup(loaded.stop)
        for name in [name for name in sys.modules if name == "PySide6" or name.startswith("PySide6.")]:
            del sys.modules[name]
        self.asked = []

    def probe(self, reason):
        def run(binding):
            self.asked.append(binding)
            return reason
        return run

    def test_pyside6_that_will_not_open_falls_back_to_pyqt5(self):
        why = "Could not load the Qt platform plugin \"xcb\" (xcb-cursor)"
        self.assertEqual(qt.settle({}, NOWHERE, present=self.BOTH, probe=self.probe(why)), why)
        self.assertEqual(qt.BINDING, qt.PYQT5)
        self.assertEqual(self.asked, [qt.PYSIDE6])

    def test_pyside6_that_opens_stays(self):
        self.assertIsNone(qt.settle({}, NOWHERE, present=self.BOTH, probe=self.probe(None)))
        self.assertEqual(qt.BINDING, qt.PYSIDE6)

    def test_no_probe_once_pyside6_is_loaded(self):
        sys.modules["PySide6.QtCore"] = types.ModuleType("PySide6.QtCore")
        self.assertIsNone(qt.settle({}, NOWHERE, present=self.BOTH, probe=self.probe("x")))
        self.assertEqual(self.asked, [])

    def test_no_probe_when_there_is_nothing_to_fall_back_to_or_it_was_named(self):
        only = {"PySide6"}.__contains__
        self.assertIsNone(qt.settle({}, NOWHERE, present=only, probe=self.probe("x")))
        self.assertIsNone(qt.settle({qt.ENV: "pyside6"}, NOWHERE, present=self.BOTH, probe=self.probe("x")))
        self.assertEqual(self.asked, [])
        self.assertEqual(qt.BINDING, qt.PYSIDE6)

    def test_the_probe_opens_a_window_in_a_child(self):
        seen = {}

        def run(command, **kwargs):
            seen["command"] = command
            return types.SimpleNamespace(returncode=-6, stderr=(
                b"qt.qpa.plugin: From 6.5.0, xcb-cursor0 or libxcb-cursor0 is needed to load the Qt xcb platform plugin.\n"
                b"Aborted\n"))

        reason = qt.can_show(qt.PYSIDE6, run=run)
        self.assertEqual(seen["command"][0], sys.executable)
        self.assertIn("QApplication(['probe'])", seen["command"][-1])
        self.assertIn("PySide6.QtWidgets", seen["command"][-1])
        self.assertIn("xcb-cursor", reason)
        self.assertIsNone(qt.can_show(qt.PYSIDE6, run=lambda *a, **k: types.SimpleNamespace(returncode=0, stderr=b"")))

    def test_the_gui_settles_before_it_imports_qt(self):
        import ast

        tree = ast.parse((ROOT / "smvwp_cli.py").read_text(encoding="utf-8"))
        command_gui = next(node for node in ast.walk(tree)
                           if isinstance(node, ast.FunctionDef) and node.name == "command_gui")
        settle_at = min(node.lineno for node in ast.walk(command_gui)
                        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "settle")
        qt_import_at = min(node.lineno for node in ast.walk(command_gui)
                           if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("smvwp.qt."))
        self.assertLess(settle_at, qt_import_at)


class PySide6NamesTests(unittest.TestCase):
    """PySide6 장비에서 PyQt5 이름 그대로 쓴 화면 코드가 돈다."""

    def setUp(self):
        self.signal, self.action, self.label = object(), object(), object()
        modules = fake_binding("PySide6", QtCore={"Signal": self.signal, "Qt": "qt"},
                               QtGui={"QAction": self.action, "QShortcut": "shortcut"},
                               QtWidgets={"QLabel": self.label})
        patcher = patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        binding = patch.object(qt, "BINDING", qt.PYSIDE6)
        binding.start()
        self.addCleanup(binding.stop)

    def test_renamed_and_moved_names(self):
        self.assertIs(qt.attribute("QtCore", "pyqtSignal"), self.signal)
        self.assertIs(qt.attribute("QtWidgets", "QAction"), self.action)     # Qt 6 은 QtGui 에
        self.assertEqual(qt.attribute("QtWidgets", "QShortcut"), "shortcut")
        self.assertIs(qt.attribute("QtWidgets", "QLabel"), self.label)

    def test_from_import_goes_through_the_module(self):
        from smvwp.qt.QtCore import pyqtSignal
        from smvwp.qt.QtWidgets import QAction

        self.assertIs(pyqtSignal, self.signal)
        self.assertIs(QAction, self.action)

    def test_missing_and_dunder_names_raise_attribute_error(self):
        with self.assertRaises(AttributeError):
            qt.attribute("QtCore", "pyqtNothing")
        with self.assertRaises(AttributeError):
            qt.attribute("QtCore", "__path__")      # import 가 하위 모듈인지 물을 때

    def test_sip_goes_through_shiboken6(self):
        valid = {"alive": True, "gone": False}
        deleted = []
        shiboken6 = types.ModuleType("shiboken6")
        shiboken6.isValid = lambda obj: valid[obj]
        shiboken6.delete = deleted.append
        shiboken6.getCppPointer = lambda obj: (1234,)
        with patch.dict(sys.modules, {"shiboken6": shiboken6}):
            self.assertFalse(qt_sip.isdeleted("alive"))
            self.assertTrue(qt_sip.isdeleted("gone"))
            qt_sip.delete("alive")
            self.assertEqual(qt_sip.unwrapinstance("alive"), 1234)
        self.assertEqual(deleted, ["alive"])

    def test_versions_read_pyside6_and_qt(self):
        sys.modules["PySide6.QtCore"].qVersion = lambda: "6.9.3"
        self.assertEqual(qt.versions(), ("6.9.3", "6.9.3"))
        self.assertEqual(qt.describe(), "PySide6 6.9.3 (Qt 6.9.3)")


class NoDirectImportTests(unittest.TestCase):
    """PyQt5 를 직접 가져오는 줄이 남으면 PySide6 만 있는 장비에서 그 창이 ImportError 로 죽는다."""

    ALLOWED = {"smvwp/qt/sip.py"}       # PyQt5 의 sip 를 꺼내는 곳

    def test_nothing_imports_pyqt5_or_pyside6_directly(self):
        pattern = re.compile(r"^\s*(from|import)\s+(PyQt5|PySide6|shiboken6)\b", re.M)
        files = list((ROOT / "smvwp").rglob("*.py")) + list((ROOT / "tests").glob("*.py")) + list(ROOT.glob("*.py"))
        found = []
        for path in files:
            rel = path.relative_to(ROOT).as_posix()
            if rel in self.ALLOWED or "__pycache__" in rel:
                continue
            for match in pattern.finditer(path.read_text(encoding="utf-8")):
                found.append(f"{rel}: {match.group(0).strip()}")
        self.assertEqual(found, [])

    def test_no_exec_underscore_left(self):
        """`exec_` 는 PySide6 에서 빠진다. PyQt5 도 `exec` 를 받는다 - 둘 다 되는 이름으로만."""

        pattern = re.compile(r"[.\"']exec_(?![A-Za-z0-9_])|def exec_\(")
        files = list((ROOT / "smvwp").rglob("*.py")) + list((ROOT / "tests").glob("*.py")) + list(ROOT.glob("*.py"))
        found = [path.relative_to(ROOT).as_posix() for path in files
                 if "__pycache__" not in str(path) and path.name != "test_qt_binding.py"
                 and pattern.search(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])


def _qt_enum_members():
    """고른 바인딩의 열거값 이름 - {이름: 클래스 이름들}. 바인딩이 없으면 빈 것."""

    import enum

    members = {}
    for name in ("QtCore", "QtGui", "QtWidgets"):
        try:
            module = qt.module(name)
        except ImportError:
            return {}
        for class_name in dir(module):
            cls = getattr(module, class_name)
            if not isinstance(cls, type):
                continue
            for attr in dir(cls):
                if not attr[:1].isupper():
                    continue
                try:
                    value = getattr(cls, attr)
                except Exception:
                    continue
                if isinstance(value, type) and issubclass(value, enum.Enum):          # PySide6
                    for member in value.__members__:
                        members.setdefault(member, set()).add(class_name)
                elif type(type(value)).__name__ == "enumtype":                       # PyQt5 (sip)
                    members.setdefault(attr, set()).add(class_name)
    return members


class PySide6PitfallTests(unittest.TestCase):
    """PyQt5 에서만 되는 쓰임 - PySide6 장비에서 그 창 · 그 슬롯만 조용히 죽는다 (2026-12-11 PySide6 전체 시험 36 실패)."""

    FILES = [path for path in list((ROOT / "smvwp").rglob("*.py")) + list((ROOT / "tests").glob("*.py"))
             + list(ROOT.glob("*.py")) if "__pycache__" not in str(path)]

    def test_no_pyqt5_only_methods(self):
        """`QDate.toPyDate()` 따위는 PySide6 에 없다 (`toPython()`) - 휴일 달력의 누름 · 칠하기가 안 됐다."""

        pattern = re.compile(r"\.toPy(Date|DateTime|Time|Object)\(")
        found = [path.relative_to(ROOT).as_posix() for path in self.FILES
                 if path.name != "test_qt_binding.py" and pattern.search(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])

    @unittest.skipIf(qt.BINDING is None, "화면 라이브러리 없음")
    def test_enum_values_come_from_the_class_not_an_instance(self):
        """`header.Stretch` · `dialog.Accepted` 는 PyQt5 만 된다 - `QHeaderView.Stretch` · `QDialog.Accepted` 로.
        (폴더 트리 창이 PySide6 에서 열리지 않았다.) 이름만 보던 것을 호출 · 속성 뒤로도 넓힘 -
        `self.text.textCursor().End` 가 빠져나가 검증별 결과 보기가 PySide6 실기에서 죽었다 (2026-12-17)."""

        import ast

        members = {name for name in _qt_enum_members() if any(ch.islower() for ch in name)}
        self.assertIn("Stretch", members)
        allowed = {"context.Array", "context.Value"}     # multiprocessing 의 것
        found = []
        for path in self.FILES:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imported = {alias.asname or alias.name.split(".")[0]
                        for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                        for alias in node.names}
            called = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
            for node in ast.walk(tree):
                if not isinstance(node, ast.Attribute) or node.attr not in members or id(node) in called:
                    continue
                base = node.value
                if isinstance(base, ast.Name):
                    if base.id in imported or base.id[:1].isupper():
                        continue
                elif isinstance(base, ast.Attribute):
                    if base.attr[:1].isupper():
                        continue        # `Qt.AlignmentFlag.AlignLeft` 같은 클래스 길
                elif not isinstance(base, ast.Call):
                    continue
                text = ast.unparse(node)
                if text not in allowed:
                    found.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}: {text}")
        self.assertEqual(found, [])

    def test_receivers_is_not_called_directly(self):
        """`self.receivers(self.sig)` 는 PyQt5 만, 문자열 서명은 PySide6 만 받는다 - 스캔 탭의 '폴더 트리'가
        PySide6 에서 열리지 않았다. `qt.signal_connected(obj, "sig")` 로."""

        pattern = re.compile(r"\.receivers\(")
        found = [path.relative_to(ROOT).as_posix() for path in self.FILES
                 if path.name != "test_qt_binding.py" and path.parent.name != "qt"
                 and pattern.search(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])

    @unittest.skipIf(qt.BINDING is None, "화면 라이브러리 없음")
    def test_signal_connected_sees_a_receiver(self):
        QObject = qt.attribute("QtCore", "QObject")
        signal = qt.attribute("QtCore", "pyqtSignal")

        class Box(QObject):
            asked = signal(str)
            other = signal()

        box = Box()
        self.assertFalse(qt.signal_connected(box, "asked"))
        box.asked.connect(lambda text: None)
        self.assertTrue(qt.signal_connected(box, "asked"))
        self.assertFalse(qt.signal_connected(box, "other"))
        self.assertFalse(qt.signal_connected(box, "없는 이름"))

    def test_painter_calls_take_a_polygon_not_loose_points(self):
        """`painter.drawPolyline(*points)` 는 PyQt5 만 받는다 - PySide6 는 TypeError 를 내고, 그 예외로
        end() 를 건너뛰어 리눅스 첫 실행(화살표 그림이 아직 없을 때)이 세그폴트로 죽었다 (CI tests-pyside6)."""

        pattern = re.compile(r"\.draw\w+\(\*")
        found = [path.relative_to(ROOT).as_posix() for path in self.FILES
                 if path.name != "test_qt_binding.py" and pattern.search(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])

    @unittest.skipIf(qt.BINDING is None, "화면 라이브러리 없음")
    def test_arrow_images_are_drawn_on_a_fresh_machine(self):
        """그림이 아직 없는 장비(임시 폴더가 빈 곳)에서 실제로 그린다 - 개발 PC 에는 PyQt5 가 그려 둔 그림이
        남아 있어 PySide6 의 그리기 길이 한 번도 돌지 않았다."""

        from tests.test_gui_smoke import _app
        from smvwp.gui import theme

        _app()
        with tempfile.TemporaryDirectory() as tmp, patch("tempfile.gettempdir", return_value=tmp):
            images = theme.arrow_images()
            self.assertEqual(sorted(images), sorted(f"{shape}{name}" for shape in ("down", "up", "check")
                                                     for name in ("", "_off", "_on")))
            for path in images.values():
                self.assertTrue(path.startswith(tmp.replace("\\", "/")), path)
                self.assertGreater(Path(path).stat().st_size, 0, path)

    def test_repaint_loops_do_not_call_update_on_views_without_an_index(self):
        """`for widget in findChildren(QWidget): widget.update()` - PySide6 의 표 · 목록은 `update(index)` 만
        받아 TypeError (테마를 바꾸면 창이 멈췄다). `QWidget.update(widget)` 로."""

        pattern = re.compile(r"for (\w+) in [^\n]*findChildren\(QWidget\):\n\s+\1\.update\(\)")
        found = [path.relative_to(ROOT).as_posix() for path in self.FILES
                 if path.name != "test_qt_binding.py" and pattern.search(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])


class DiagnosticsTests(unittest.TestCase):
    QT65 = ("qt.qpa.xcb: could not connect to display\n"
            "qt.qpa.plugin: From 6.5.0, xcb-cursor0 or libxcb-cursor0 is needed to load the Qt xcb platform plugin.\n"
            "qt.qpa.plugin: Could not load the Qt platform plugin \"xcb\" in \"\" even though it was found.\n")

    def test_the_xcb_cursor_line_is_the_reason(self):
        self.assertIn("xcb-cursor0", diagnostics._plugin_reason(self.QT65))
        self.assertEqual(diagnostics._plugin_reason("first\nsecond"), "first")

    def test_report_says_how_to_get_around_a_missing_xcb_cursor(self):
        result = {
            "ok": True, "python": {"current": "3.12.1", "required": "3.12", "ok": True}, "modules": {},
            "pyqt5": {"available": True, "binding": "PySide6", "pyqt_version": "6.9.3", "qt_version": "6.9.3"},
            "display": {"checked": True, "ok": False, "missing": [], "binding": "PySide6",
                        "reason": diagnostics._plugin_reason(self.QT65)},
            "data_dir": {"configured": False, "ok": True, "path": None, "error": None},
        }
        report = diagnostics.format_report(result)
        self.assertIn("PySide6: 6.9.3 / Qt 6.9.3 - OK", report)
        self.assertIn("libxcb-cursor.so.0", report)
        self.assertIn(".storage_manager_vwp/lib", report)
        self.assertIn("STORAGE_MANAGER_QT pyqt5", report)

    def test_no_library_at_all_is_said_plainly(self):
        with patch.object(qt, "choose", return_value=None):
            result = diagnostics.check_pyqt5()
        self.assertFalse(result["available"])
        self.assertIn("PySide6", result["error"])

    def test_field_code_carries_pyside6_and_old_codes_still_read(self):
        """`F` 칸 끝에 PySide6 를 붙였다 - 옛 코드(9 칸)는 PySide6 줄 없이 그대로 풀린다."""

        from smvwp import field_check

        new = "\n".join(field_check.decode_code("SM D1211.2 F1111111011", lambda site: []))
        self.assertIn("PySide6: 됨", new)
        self.assertIn("libxcb-cursor: 안 됨", new)
        old = "\n".join(field_check.decode_code("SM D1210.5 F111111101", lambda site: []))
        self.assertIn("PyQt5: 됨", old)
        self.assertNotIn("PySide6", old)

    def test_run_csh_looks_in_the_lib_folders_first(self):
        text = (ROOT / "run.csh").read_text(encoding="utf-8")
        self.assertIn('"$HOME/.storage_manager_vwp/lib"', text)
        self.assertIn("LD_LIBRARY_PATH", text)


class StartCheckTests(unittest.TestCase):
    """run.csh 가 띄울 때마다 하는 점검(`--python-only`)에 무엇으로 띄우는지 (2026-12-16 사용자
    "돌리면 PySide6환경인지도 표시해줘 점검하는쪽에"). 예전에는 'PyQt5: 점검 생략' 만 찍혀
    PySide6 장비에서도 PyQt5 로 도는 것처럼 보였다. Qt 는 가져오지 않는다 (설치 기록만)."""

    VERSIONS = {"PyQt5": "5.15.9", "PySide6": "6.9.3"}

    def start_check(self, have, environ=None, env_file=None):
        """`python -m smvwp.diagnostics --python-only` 의 출력 - `have` 만 깔린 장비, 집은 빈 임시 폴더."""

        import contextlib
        import io
        import os

        home = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, home, True)
        if env_file is not None:
            (home / ".storage_manager_vwp").mkdir()
            (home / ".storage_manager_vwp" / "env").write_text(env_file, encoding="utf-8")
        environ = {key: value for key, value in os.environ.items() if key != qt.ENV} | (environ or {})
        out = io.StringIO()
        with patch.object(Path, "home", return_value=home), patch.dict(os.environ, environ, clear=True), \
                patch.object(qt, "installed", set(have).__contains__), \
                patch.object(qt, "installed_version", self.VERSIONS.get), \
                patch.object(qt, "versions", side_effect=AssertionError("Qt 를 가져왔다")), \
                patch.object(sys, "argv", ["diagnostics", "--python-only"]), contextlib.redirect_stdout(out):
            diagnostics._main()
        text = out.getvalue()
        self.assertNotIn("점검 생략", text)
        return text, home

    def test_a_pyside6_machine_says_pyside6(self):
        text, _home = self.start_check({"PySide6"})
        self.assertIn("화면 라이브러리: PySide6 6.9.3 (STORAGE_MANAGER_QT 안 정함 = auto · PyQt5 없음)", text)

    def test_both_on_auto_open_pyqt5_and_say_how_to_try_pyside6(self):
        text, _home = self.start_check({"PyQt5", "PySide6"})
        self.assertIn("화면 라이브러리: PyQt5 5.15.9 (STORAGE_MANAGER_QT 안 정함 = auto · PySide6 6.9.3 도 있음)", text)
        self.assertNotIn("넘어갑니다", text)
        self.assertIn("PySide6 로 띄우려면: setenv STORAGE_MANAGER_QT pyside6", text)

    def test_the_env_file_is_named_when_it_picked(self):
        text, home = self.start_check({"PyQt5", "PySide6"}, env_file="STORAGE_MANAGER_QT=pyside6\n")
        where = home / ".storage_manager_vwp" / "env"
        self.assertIn(f"화면 라이브러리: PySide6 6.9.3 (STORAGE_MANAGER_QT=pyside6 ({where}) · PyQt5 5.15.9 도 있음)", text)
        self.assertNotIn("띄우려면", text)       # 사람이 고른 것 - 바꾸는 법을 들이밀지 않는다

    def test_a_missing_pick_says_the_window_will_not_open(self):
        text, _home = self.start_check({"PyQt5"}, environ={qt.ENV: "pyside6"})
        self.assertIn("화면 라이브러리: PySide6 없음 (STORAGE_MANAGER_QT=pyside6) - 창을 못 띄웁니다", text)
        self.assertIn("PyQt5 5.15.9 는 있음 - 그것으로: setenv STORAGE_MANAGER_QT pyqt5", text)
        text, _home = self.start_check(set(), environ={qt.ENV: "qt7"})
        self.assertIn("STORAGE_MANAGER_QT=qt7 - 모르는 값이라 auto · PyQt5 · PySide6 둘 다 없음) - 창을 못 띄웁니다", text)

    def test_the_version_comes_from_the_install_record(self):
        from importlib import metadata

        def version(dist):
            if dist == "PySide6_Essentials":
                return "6.9.3"
            raise metadata.PackageNotFoundError(dist)

        with patch.object(metadata, "version", version):
            self.assertEqual(qt.installed_version("PySide6"), "6.9.3")     # Essentials 만 깔린 장비
            self.assertIsNone(qt.installed_version("PyQt5"))

    def test_the_full_diagnosis_has_the_same_line(self):
        result = {
            "ok": True, "python": {"current": "3.12.1", "required": "3.12", "ok": True}, "modules": {},
            "pyqt5": {"available": True, "binding": "PySide6", "pyqt_version": "6.9.3", "qt_version": "6.9.3"},
            "qt_choice": {"picked": "PySide6", "wanted": "pyside6", "value": "pyside6", "env_file": None,
                          "installed": {"PyQt5": None, "PySide6": "6.9.3"}},
            "display": {"checked": False}, "data_dir": {"configured": False, "ok": True, "path": None, "error": None},
        }
        report = diagnostics.format_report(result)
        self.assertIn("화면 라이브러리: PySide6 6.9.3 (STORAGE_MANAGER_QT=pyside6 · PyQt5 없음)", report)
        self.assertIn("PySide6: 6.9.3 / Qt 6.9.3 - OK", report)

    def test_the_field_code_says_which_one_opens(self):
        from smvwp import field_check

        report, lines = field_check.Report(), []
        with patch.object(field_check, "_run", return_value=(0, "6.9.3 (Qt 6.9.3)")), \
                patch.object(qt, "installed", {"PyQt5", "PySide6"}.__contains__), \
                patch.object(qt, "choose", return_value=qt.PYSIDE6):
            field_check._qt(report, lines)
        self.assertIs(report.flags["qt_pyside6"], True)
        said = "\n".join(field_check.decode_code("SM D1216.2 F11111111111", lambda site: []))
        self.assertIn("쓰는 것 PySide6 (아니면 PyQt5): 됨", said)
        said = "\n".join(field_check.decode_code("SM D1216.2 F11111111110", lambda site: []))
        self.assertIn("쓰는 것 PySide6 (아니면 PyQt5): 안 됨", said)


if __name__ == "__main__":
    unittest.main()
