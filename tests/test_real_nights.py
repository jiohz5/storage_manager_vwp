"""진짜 폴더를 진짜 순회로 몇 밤 - 스캔 → run 폴더별 → 과제 이력 → 내보내기가 한 줄로 이어지나 (2027-01-02).

다른 시험들은 DB 줄을 손으로 넣고 그 뒤만 본다. 여기서는 아무것도 넣지 않는다."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from smvwp import config as config_module
from smvwp import export, nightly_scan, run_ledger, scan_view, walker


class _SlashEntry:
    """`os.scandir` 항목인데 경로가 `/` 로 이어진 것."""

    def __init__(self, entry, folder):
        self._entry, self.path = entry, f"{folder}/{entry.name}"

    def __getattr__(self, name):
        return getattr(self._entry, name)


class _SlashScan:
    def __init__(self, folder):
        self._folder, self._scan = folder, os.scandir(folder)

    def __enter__(self):
        return (_SlashEntry(entry, self._folder) for entry in self._scan)

    def __exit__(self, *_error):
        self._scan.close()


def _slashes():
    """개발 PC(윈도우)에서도 실기처럼 `/` 로 걷게 - 순회가 보는 `os` 만 바꾼다."""

    path = SimpleNamespace(**{name: getattr(os.path, name) for name in dir(os.path) if not name.startswith("__")})
    path.join = lambda *parts: "/".join(parts)
    names = {name: getattr(os, name) for name in dir(os) if not name.startswith("__")}
    return mock.patch.object(walker, "os", SimpleNamespace(**{**names, "path": path, "scandir": _SlashScan}))


class RealNightsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(os.path.realpath(folder.name))
        self.store, self.data = base / "store", base / "data"
        self.data.mkdir()
        for run in ("taskA/00_run_1201", "taskA/01_run_1215", "deep/er/taskB/00_run_1220"):
            self.put(f"{run}/BACKUP/a.gds", 64)
            self.put(f"{run}/work/b.log", 32)
        self.lister = None
        self.config = config_module.load_config(self.data)
        self.account = config_module.add_account(self.config, "pa", self.store.as_posix(), data_dir=self.data)
        self.account.path = self.store.as_posix()       # 윈도우는 `\\` 로 바꿔 둔다
        self.config.settings.scan_in_processes = False
        config_module.save_config(self.data, self.config)
        if os.name != "posix":
            patch = _slashes()
            patch.start()
            self.addCleanup(patch.stop)
            self.lister = lambda folder: [f"{folder}/{name}" for name in sorted(os.listdir(folder))]

    def put(self, name, kb):
        place = self.store / name
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(b"x" * 1024 * kb)

    def night(self):
        summary = nightly_scan.run_nightly_scan(
            self.data, self.config, triggered_by="manual", bypass_window=True, full_power=True,
            baseline_warmup_seconds=0, top_level_lister=self.lister)
        self.assertEqual(summary.status, "completed")
        return scan_view.load(self.data, self.config).accounts[0]

    def runs(self):
        root = self.store.as_posix() + "/"
        ledger = run_ledger.load(self.data, self.account.account_id)
        return {path[len(root):]: row for path, row in ledger["runs"].items()}

    def test_a_run_lives_grows_and_is_deleted(self):
        first = self.night()
        self.assertEqual(first.runs["count"], 3)
        self.assertEqual(set(self.runs()), {"taskA/00_run_1201", "taskA/01_run_1215", "deep/er/taskB/00_run_1220"})
        self.assertEqual(self.runs()["taskA/00_run_1201"]["stages"], ["BACKUP"])

        shutil.rmtree(self.store / "taskA/00_run_1201")
        self.put("taskA/01_run_1215/work/c.gds", 3000)
        self.put("taskA/02_run_0102/work/d.gds", 100)
        second = self.night()
        self.assertEqual((second.runs["count"], second.runs["new"], second.runs["gone"]), (3, 1, 1))
        rows = self.runs()
        self.assertEqual([name for name, row in rows.items() if row["gone"]], ["taskA/00_run_1201"])
        self.assertGreater(rows["taskA/00_run_1201"]["kb"], 0)
        self.assertGreater(rows["taskA/01_run_1215"]["peak"], 3000)
        self.assertEqual((rows["taskA/02_run_0102"]["known_start"], rows["taskA/01_run_1215"]["known_start"]),
                         (True, False))

        second.ledger = run_ledger.view(run_ledger.load(self.data, self.account.account_id))
        columns, lines = export.rows_of("history", SimpleNamespace(accounts=[second]))
        gone = [line for line in lines if line[columns.index("deleted")]]
        self.assertEqual((len(lines), len(gone)), (4, 1))

    def test_an_update_starts_the_history_from_the_last_pass(self):
        """옛 판이 남긴 자료에는 대장이 없다 - 준비(`prepare`)가 스캔 없이 시작한다."""

        self.night()
        run_ledger.path_for(self.data, self.account.account_id).unlink()
        self.assertEqual(nightly_scan.fill_ledgers(self.data, self.config), 1)
        self.assertEqual(len(self.runs()), 3)
        self.assertEqual(nightly_scan.fill_ledgers(self.data, self.config), 0)


if __name__ == "__main__":
    unittest.main()
