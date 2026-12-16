"""데이터 폴더를 남도 열 수 있나 (`smvwp.share_access`, 2026-12-16).

사용자 "공용으로 쓰게 하려는데 config.json 의 권한 문제 - 데이터 폴더 자체를 744 로 해서 그런
건지". 폴더는 r 만으로는 안의 파일을 못 연다 (x 가 들어가기). 남의 창은 파이썬 오류로 멈췄다.
윈도에서는 권한 비트가 뜻이 없어 stat · access 를 흉내 낸다.
"""

import contextlib
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import smvwp_cli  # noqa: E402
from smvwp import config as config_module, share_access, status_check  # noqa: E402

DIR = stat.S_IFDIR
FILE = stat.S_IFREG


class _Tree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(os.path.abspath(self._tmp.name)) / "smvwp_data"
        (self.data / "view").mkdir(parents=True)
        (self.data / "config.json").write_text("{}", encoding="utf-8")
        (self.data / "scan.db").write_text("", encoding="utf-8")
        (self.data / "view" / "home.json").write_text("{}", encoding="utf-8")
        # 경로마다 권한 - 없는 것은 열린 것 (폴더 755, 파일 644).
        self.modes = {}

    def mode_of(self, path) -> int:
        path = os.path.abspath(str(path))
        if path in self.modes:
            return self.modes[path]
        return (DIR | 0o755) if os.path.isdir(path) else (FILE | 0o644)

    def fake_stat(self, path):
        if not os.path.exists(str(path)):
            raise FileNotFoundError(path)
        return SimpleNamespace(st_mode=self.mode_of(path), st_uid=1000)

    def set_mode(self, path, bits) -> None:
        path = os.path.abspath(str(path))
        self.modes[path] = (DIR if os.path.isdir(path) else FILE) | bits


class EntryTests(_Tree):
    """남이 띄울 때 - 어디서 막혔나."""

    def access_by_others(self, path, want) -> bool:
        mode = self.mode_of(path)
        return bool(mode & (0o001 if want == os.X_OK else 0o004))

    def problem(self):
        return share_access.entry_problem(self.data, access=self.access_by_others,
                                          stat=self.fake_stat, posix=True)

    def test_a_744_data_folder_is_named_with_its_mode_and_the_fix(self):
        self.set_mode(self.data, 0o744)
        said = self.problem()
        self.assertIn(f"{self.data} 에 들어갈 권한이 없습니다", said)
        self.assertIn("744 (rwxr--r--)", said)
        self.assertIn("x 가 있어야", said)
        self.assertIn(f"chmod -R o+rX {self.data}", said)

    def test_a_closed_folder_above_needs_only_x(self):
        self.set_mode(self.data.parent, 0o700)
        said = self.problem()
        self.assertIn(f"{self.data.parent} 에 들어갈 권한이 없습니다", said)
        self.assertIn(f"chmod o+x {self.data.parent}", said)

    def test_an_unreadable_config_is_named(self):
        self.set_mode(self.data / "config.json", 0o600)
        said = self.problem()
        self.assertIn("config.json 를 읽을 권한이 없습니다", said)
        self.assertIn("600 (rw-------)", said)

    def test_an_open_folder_has_no_problem(self):
        self.assertIsNone(self.problem())

    def test_windows_has_no_mode_bits(self):
        self.set_mode(self.data, 0o744)
        self.assertIsNone(share_access.entry_problem(
            self.data, access=self.access_by_others, stat=self.fake_stat, posix=False))


class OthersTests(_Tree):
    """관리자가 띄울 때 - 남이 못 여는 곳을 미리."""

    def found(self, umask=0o022):
        return share_access.others_problems(self.data, stat=self.fake_stat, umask=umask, posix=True)

    def test_a_744_data_folder_is_one_folder_others_cannot_enter(self):
        self.set_mode(self.data, 0o744)
        found = self.found()
        self.assertFalse(found.ok)
        self.assertEqual(found.dirs, [str(self.data)])
        self.assertEqual(found.files, [])
        self.assertIn("폴더 1 못 엶", found.summary())
        self.assertIn("744 (rwxr--r--)", found.summary())
        self.assertEqual(found.fix(), f"chmod -R o+rX {self.data}")

    def test_unreadable_files_and_a_closed_folder_above(self):
        self.set_mode(self.data.parent, 0o711 & ~0o001)
        self.set_mode(self.data / "scan.db", 0o600)
        self.set_mode(self.data / "view" / "home.json", 0o640)
        found = self.found()
        self.assertEqual(found.parents, [str(self.data.parent)])
        self.assertEqual(sorted(found.files), sorted([str(self.data / "scan.db"),
                                                      str(self.data / "view" / "home.json")]))
        self.assertIn("파일 2", found.summary())
        self.assertTrue(found.fix().startswith(f"chmod o+x {self.data.parent} ; chmod -R o+rX"))

    def test_open_to_the_group_is_said(self):
        self.set_mode(self.data, 0o750)
        self.assertTrue(self.found().group_only)
        self.assertIn("같은 그룹은 엶", self.found().summary())

    def test_a_closed_umask_is_said_even_when_today_is_open(self):
        found = self.found(umask=0o077)
        self.assertFalse(found.ok)
        self.assertIn("umask 077", found.summary())
        self.assertIn("umask 022", found.fix())

    def test_all_open_is_ok(self):
        self.assertTrue(self.found().ok)


class ConfigTests(_Tree):
    """설정 읽기 - 들어갈 수 없으면 파이썬 오류가 아니라 까닭이 든 ConfigError."""

    def test_a_folder_others_cannot_enter_says_why_not_a_traceback(self):
        real_exists = Path.exists

        def exists(path, *args, **kwargs):
            if path.name == "config.json":
                raise PermissionError(13, "Permission denied", str(path))
            return real_exists(path, *args, **kwargs)

        with patch.object(Path, "exists", exists), \
                patch.object(share_access, "entry_problem", return_value="여기가 막힘 - chmod -R o+rX"):
            with self.assertRaises(config_module.ConfigError) as caught:
                config_module.load_config(self.data, read_only=True)
        self.assertIn("여기가 막힘", str(caught.exception))

    def test_without_a_reason_it_still_names_the_file(self):
        with patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied")), \
                patch.object(share_access, "entry_problem", return_value=None):
            with self.assertRaises(config_module.ConfigError) as caught:
                config_module.load_config(self.data, read_only=True)
        self.assertIn("열 권한이 없습니다", str(caught.exception))


class AdminSaysTests(_Tree):
    def test_the_admin_start_prints_what_others_cannot_open(self):
        config_module.save_config(self.data, config_module.AppConfig(
            settings=config_module.Settings(), accounts=[]))
        closed = share_access.Shares(data_dir=str(self.data), dirs=[str(self.data)],
                                     first_mode="744 (rwxr--r--)")
        args = smvwp_cli.build_parser().parse_args(["gui"])
        out = io.StringIO()
        with patch.object(share_access, "others_problems", return_value=closed), \
                patch("smvwp.admin_user.current_user", lambda: "jioh"), \
                contextlib.redirect_stdout(out):
            start = smvwp_cli.gui_start(args, self.data, home=self.data.parent / "home")
        config_module.set_read_only(False)
        self.assertTrue(start.admin)
        self.assertIn("공용 읽기: 다른 사용자가 폴더 1 못 엶", out.getvalue())
        self.assertIn(f"chmod -R o+rX {self.data}", out.getvalue())

    def test_the_status_check_has_a_shared_read_line(self):
        closed = share_access.Shares(data_dir=str(self.data), files=[str(self.data / "scan.db")])
        with patch.object(share_access, "others_problems", return_value=closed):
            item = status_check._shares(self.data)
        self.assertEqual((item.key, item.level), ("share", status_check.WARN))
        self.assertIn("파일 1 못 엶", item.value)
        self.assertIn("chmod -R o+rX", item.hint)
        with patch.object(share_access, "others_problems",
                          return_value=share_access.Shares(data_dir=str(self.data))):
            self.assertEqual(status_check._shares(self.data).level, status_check.OK)


if __name__ == "__main__":
    unittest.main()
