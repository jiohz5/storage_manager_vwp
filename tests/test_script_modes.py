"""실행 스크립트의 실행 권한 - 압축을 풀 때마다 `chmod +x *sh` 를 치지 않게.

GitHub 의 zip 에는 실행 권한(755)이 실려 있다. 그런데 사내로 들여오는 길(망연계)이나
푸는 도구(`python3 -m zipfile` 등)에서 빠지면, 사람이 풀 때마다 `chmod +x` 를 쳐야 했다.
그 길은 이쪽에서 고칠 수 없으니 빠져도 저절로 돌아오게 한다.

- git 에는 스크립트가 모두 755 로 들어 있다 (윈도에서 새로 만든 스크립트가 644 로 들어가지 않게).
- 스크립트 하나를 `csh run.csh` 처럼 돌리면 옆 스크립트들의 권한을 되살린다.
- 프로그램(`smvwp_cli.py`)이 돌 때마다 되살린다 - cron 의 수집은 파이썬으로 돌아
  권한이 필요 없으니, 같은 자리에 풀었으면 15분 안에 돌아온다.
"""

import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from smvwp import paths

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = sorted(path.name for path in ROOT.iterdir() if path.suffix in (".sh", ".csh"))
CSH = shutil.which("tcsh") or shutil.which("csh")


class ScriptModeTests(unittest.TestCase):
    def test_there_are_scripts_to_look_after(self):
        self.assertTrue({"run.csh", "setup_cron.csh", "check_env.sh"} <= set(SCRIPTS), SCRIPTS)

    def test_git_records_every_script_as_executable(self):
        if shutil.which("git") is None or not (ROOT / ".git").exists():
            self.skipTest("git 저장소가 아님")
        listed = subprocess.run(["git", "ls-files", "-s", *SCRIPTS], cwd=str(ROOT),
                                capture_output=True, text=True, check=True).stdout
        modes = {line.split("\t")[1]: line.split()[0] for line in listed.splitlines()}
        self.assertEqual({name: modes.get(name) for name in SCRIPTS},
                         {name: "100755" for name in SCRIPTS})

    def test_every_script_hands_the_bit_back_to_its_neighbours(self):
        for name in SCRIPTS:
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertRegex(text, re.compile(r"chmod \+x .*\*\.csh.*\*\.sh"), name)

    @unittest.skipUnless(os.name == "posix", "실행 권한은 리눅스에서만 (CI)")
    def test_lost_bits_come_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in SCRIPTS + ["smvwp_cli.py", "README.md"]:
                (folder / name).write_text("#\n", encoding="utf-8")
                os.chmod(folder / name, 0o644)
            fixed = paths.restore_exec_bits(folder)
            self.assertEqual(sorted(fixed), SCRIPTS)
            for name in SCRIPTS:
                self.assertTrue(os.access(folder / name, os.X_OK), name)
            self.assertEqual(stat.S_IMODE((folder / "README.md").stat().st_mode), 0o644)
            self.assertEqual(paths.restore_exec_bits(folder), [])   # 이미 있으면 손대지 않는다

    @unittest.skipUnless(os.name == "posix" and CSH, "csh 가 있는 리눅스에서만 (CI 는 tcsh 를 깐다)")
    def test_one_call_to_run_csh_hands_the_bits_back(self):
        """막 푼 폴더에서 `csh run.csh --diagnose` 한 번 - 파이썬 경로가 없어 멈춰도 그 전에."""

        env = {k: v for k, v in os.environ.items() if k != "STORAGE_MANAGER_PYTHON_BIN"}
        for names in (SCRIPTS, ["run.csh"]):        # 옆에 *.sh 가 없어도 멈추지 않는다
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                for name in names:
                    shutil.copy(ROOT / name, folder / name)
                    os.chmod(folder / name, 0o644)
                result = subprocess.run([CSH, "-f", str(folder / "run.csh"), "--diagnose"], cwd=tmp,
                                        env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("STORAGE_MANAGER_PYTHON_BIN", result.stdout)
                for name in names:
                    self.assertTrue(os.access(folder / name, os.X_OK), (names, name))

    def test_nothing_happens_where_there_is_no_such_bit(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "run.csh").write_text("#\n", encoding="utf-8")
            if os.name == "nt":
                self.assertEqual(paths.restore_exec_bits(Path(tmp)), [])

    def test_the_install_steps_no_longer_ask_for_chmod(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("chmod +x run.csh setup_cron.csh", readme)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
