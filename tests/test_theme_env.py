"""라이트 / 다크 고른 것을 어디에 남기나 - 이 PC 사용자의 env 파일.

`~/.storage_manager_vwp/env` 에 `STORAGE_MANAGER_THEME=dark` 한 줄 (데이터 폴더 위치를 적어
두는 폴더와 같은 곳). 환경변수 `STORAGE_MANAGER_THEME` 이 있으면 그것이 먼저다 - 다른
`STORAGE_MANAGER_*` 처럼 `setenv` 로 정해 둘 수 있다. 데이터 폴더의 `config.json` 은 여러
사람이 같이 쓰므로 거기에는 두지 않는다.

Qt 없이 돈다 - 예전 판이 남긴 QSettings 값은 `_legacy_mode` 를 바꿔 끼워 본다.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp.gui import theme


class ThemeEnvFileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        legacy = patch.object(theme, "_legacy_mode", return_value=None)
        legacy.start()
        self.addCleanup(legacy.stop)

    def env_text(self) -> str:
        return theme.env_file(self.home).read_text(encoding="utf-8")

    def test_the_choice_is_written_to_the_env_file_and_read_back(self):
        theme.save_mode(theme.LIGHT, home=self.home)
        self.assertEqual(theme.env_file(self.home), self.home / ".storage_manager_vwp" / "env")
        self.assertIn("STORAGE_MANAGER_THEME=light", self.env_text().splitlines())
        self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.LIGHT)

        theme.save_mode(theme.DARK, home=self.home)
        lines = [line for line in self.env_text().splitlines() if line.startswith(theme.THEME_ENV)]
        self.assertEqual(lines, ["STORAGE_MANAGER_THEME=dark"], "한 줄만 - 고칠 때마다 늘지 않는다")
        self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.DARK)

    def test_nothing_chosen_means_dark(self):
        self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.DARK)

    def test_the_environment_variable_comes_first(self):
        theme.save_mode(theme.DARK, home=self.home)
        environ = {"STORAGE_MANAGER_THEME": "Light"}
        self.assertEqual(theme.saved_mode(environ=environ, home=self.home), theme.LIGHT)
        self.assertEqual(theme.env_override(environ), theme.LIGHT)
        self.assertIsNone(theme.env_override({}))

    def test_other_lines_in_the_env_file_are_kept(self):
        path = theme.env_file(self.home)
        path.parent.mkdir(parents=True)
        path.write_text(
            "# 내 메모\nOTHER_SETTING=1\nexport STORAGE_MANAGER_THEME=\"dark\"\n"
            "STORAGE_MANAGER_THEME=dark\n",
            encoding="utf-8",
        )
        self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.DARK)
        theme.save_mode(theme.LIGHT, home=self.home)
        lines = self.env_text().splitlines()
        self.assertIn("# 내 메모", lines)
        self.assertIn("OTHER_SETTING=1", lines)
        self.assertEqual([line for line in lines if "STORAGE_MANAGER_THEME" in line],
                         ["STORAGE_MANAGER_THEME=light"])
        self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.LIGHT)
        self.assertEqual(list(path.parent.glob("*.tmp")), [], "옆에 쓴 임시 파일이 남지 않는다")

    def test_a_value_that_is_not_a_theme_is_ignored(self):
        theme.save_mode(theme.LIGHT, home=self.home)
        environ = {"STORAGE_MANAGER_THEME": "purple"}
        self.assertEqual(theme.saved_mode(environ=environ, home=self.home), theme.LIGHT)
        self.assertIsNone(theme.env_override(environ))
        theme.env_file(self.home).write_text("STORAGE_MANAGER_THEME=blue\n", encoding="utf-8")
        self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.DARK)

    def test_an_unreadable_env_file_still_opens_the_window(self):
        path = theme.env_file(self.home)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\xff\xfe\x00STORAGE")
        self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.DARK)
        # 못 쓰는 자리(파일이 있어야 할 곳이 폴더)여도 창은 그대로 바뀐다 - 예외가 새지 않는다.
        path.unlink()
        path.mkdir()
        theme.save_mode(theme.LIGHT, home=self.home)

    def test_what_an_earlier_version_saved_is_still_honoured(self):
        """예전 판은 QSettings(`~/.config/smvwp/`)에 남겼다 - env 파일이 없으면 그것을 본다."""

        with patch.object(theme, "_legacy_mode", return_value=theme.LIGHT):
            self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.LIGHT)
            theme.save_mode(theme.DARK, home=self.home)
            self.assertEqual(theme.saved_mode(environ={}, home=self.home), theme.DARK)


if __name__ == "__main__":
    unittest.main()
