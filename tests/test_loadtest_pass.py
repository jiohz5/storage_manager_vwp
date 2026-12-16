"""부하 시험 - 이 세기로 등록 계정 한 바퀴는 얼마나 걸리나 (2026-12-16).

사용자: "부하 세기 측정할 때 내가 등록한 계정에서 이 세기로는 얼마나 걸릴지도 같이 예상치 제공". 예전에는 단계마다
초당 몇 항목까지였고, 그것이 내 계정들로는 몇 시간 · 몇 밤인지는 사람이 셈해야 했다.

- 일감: 계정마다 마지막으로 끝낸 바퀴의 파일 수 (주인별 합계), 볼륨으로 묶음 (`loadtest.workload`).
- 예상: 갈래 하나의 초당 파일로 가장 찬 갈래를 (`loadtest.pass_seconds`) - 같은 볼륨은 한 갈래.
- 창: 단계 줄 · 베스트 줄에 '한 바퀴 약 N · 밤 M번' 알약, 자세히 복사에 단계마다 한 줄.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import config as config_module, loadtest, scan_store
from tests.test_loadtest import finished_result


class EstimateTests(unittest.TestCase):
    def test_volumes_go_to_the_least_loaded_lane_largest_first(self):
        self.assertEqual(loadtest.lane_loads([1000, 3000, 1000], 2), [3000, 2000])
        self.assertEqual(loadtest.lane_loads([5, 4, 3], 8)[:3], [5, 4, 3])

    def test_the_fullest_lane_at_one_lane_speed_sets_the_time(self):
        step = loadtest.StepResult(key="2x8", lanes=2, workers=8, seconds=10.0, files=1000)
        work = loadtest.Workload(volumes=[("v1", 3000, 2), ("v2", 1000, 1), ("v3", 1000, 1)])
        # 갈래 하나 초당 50 파일, 가장 찬 갈래 3000 파일 -> 60초
        self.assertAlmostEqual(loadtest.pass_seconds(step, work), 60.0)
        base = loadtest.StepResult(key="base", lanes=0, workers=0, seconds=10.0)
        self.assertIsNone(loadtest.pass_seconds(base, work))
        self.assertIsNone(loadtest.pass_seconds(step, loadtest.Workload()))

    def test_the_text_says_hours_and_nights(self):
        self.assertEqual(loadtest.pass_text(14 * 3600, 8.0), "한 바퀴 약 14시간 (밤 2번)")
        self.assertEqual(loadtest.pass_text(1800, 8.0), "한 바퀴 약 30분 (밤 1번)")
        self.assertEqual(loadtest.window_hours(config_module.Settings()), 8.0)


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name) / "data"
        self.data_dir.mkdir()
        accounts = []
        for name in ("proj", "pd_backup", "fresh"):
            path = Path(folder.name) / name
            path.mkdir()
            accounts.append(config_module.Account(name=name, path=str(path)))
        self.config = config_module.AppConfig(settings=config_module.Settings(), accounts=accounts)
        with scan_store.session(self.data_dir) as conn:
            for account, generation, files in ((accounts[0], 3, (100, 50)), (accounts[1], 2, (400,))):
                conn.execute("INSERT INTO account_scan_state (account_id, last_completed_generation) VALUES (?, ?)",
                             (account.account_id, generation))
                for uid, count in enumerate(files):
                    conn.execute("INSERT INTO baseline_owners (account_id, generation, uid, name, size_kb, file_count) "
                                 "VALUES (?, ?, ?, 'u', 1, ?)", (account.account_id, generation, uid, count))
                # 지난 바퀴의 것은 세지 않는다
                conn.execute("INSERT INTO baseline_owners (account_id, generation, uid, name, size_kb, file_count) "
                             "VALUES (?, ?, 99, 'old', 1, 9999)", (account.account_id, generation - 1))
            conn.commit()
        self.accounts = accounts

    def test_files_of_the_last_finished_pass_per_volume(self):
        volumes = {account.path: f"vol-{account.name}" for account in self.accounts}
        with patch("smvwp.paths.volume_key", side_effect=lambda path, source=None: volumes[str(path)]):
            work = loadtest.workload(self.data_dir, self.config)
        self.assertEqual(work.volumes, [("vol-pd_backup", 400, 1), ("vol-proj", 150, 1)])
        self.assertEqual(work.unknown, ["fresh"])
        self.assertEqual(work.backups, 1)
        self.assertEqual((work.files, work.accounts), (550, 2))

    def test_no_database_gives_no_estimate(self):
        work = loadtest.workload(Path(self.data_dir) / "nothing", self.config)
        self.assertEqual(work.volumes, [])
        self.assertEqual(len(work.unknown), 3)


try:
    from smvwp.qt import QtWidgets as _qt_widgets
    HAVE_QT = _qt_widgets is not None
except ImportError:  # pragma: no cover - PyQt5 없는 환경
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class DialogTests(unittest.TestCase):
    def setUp(self):
        from tests.test_loadtest_dialog import _app

        _app()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name) / "data"
        self.data_dir.mkdir()
        accounts = []
        for name in ("a", "b"):
            path = Path(folder.name) / "accounts" / name
            path.mkdir(parents=True)
            accounts.append(config_module.Account(name=name, path=str(path)))
        self.config = config_module.AppConfig(settings=config_module.Settings(), accounts=accounts)
        config_module.save_config(self.data_dir, self.config)
        groups = patch("smvwp.loadtest.volume_groups", return_value=[[account.path] for account in accounts])
        groups.start()
        self.addCleanup(groups.stop)
        work = patch("smvwp.loadtest.workload", return_value=loadtest.Workload(
            volumes=[("v1", 9_000_000, 1), ("v2", 1_000_000, 1)], unknown=["c"], backups=1))
        work.start()
        self.addCleanup(work.stop)

    def test_each_step_and_best_row_say_how_long_one_pass_takes(self):
        from smvwp.gui.loadtest_dialog import LoadTestDialog

        dialog = LoadTestDialog(self.data_dir, self.config)
        self.addCleanup(dialog.deleteLater)
        result = finished_result()
        for step in result.steps:
            step.seconds, step.files = 100.0, step.lanes * 100_000      # 갈래 하나 초당 1000 파일
        dialog.show_result(result)
        one = next(step for step in result.steps if step.lanes == 1)
        two = next(step for step in result.steps if step.lanes >= 2)
        # 갈래 하나면 두 볼륨을 잇달아 (1천만 파일 = 2시간 46분), 둘 이상이면 큰 볼륨이 끝을 (9백만 = 2시간 30분)
        self.assertIn("한 바퀴 2시간 46분 · 밤 1번", dialog.rows[one.key].values.texts())
        self.assertIn("한 바퀴 2시간 30분 · 밤 1번", dialog.rows[two.key].values.texts())
        row = dialog.rows[one.key]
        chip = next(chip for chip in row.values.chips if chip.text().startswith("한 바퀴"))
        self.assertIn("가장 큰 볼륨(파일 9,000,000개)", chip.toolTip())
        self.assertIn("(c)", chip.toolTip())
        self.assertTrue(any(text.startswith("한 바퀴") for text in dialog.best_rows["night"].texts()))
        dialog.copy_detail()
        from smvwp.qt.QtWidgets import QApplication as App

        copied = App.clipboard().text()
        self.assertIn("== 이 세기로 등록 계정 한 바퀴 (예상)", copied)
        self.assertIn("등록 계정 일감: 파일 10,000,000개", copied)


if __name__ == "__main__":
    unittest.main()
