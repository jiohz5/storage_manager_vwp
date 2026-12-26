"""스캔 세기 - 동시 볼륨·스레드를 한 곳에서 (2026-12-05 사용자 "8 16 32 이상의 부하 cpu메뉴는
어디있는지 못찾겠음").

## 왜

밤 동시 볼륨(평일·주말)과 계정 안 동시 작업은 '계정관리 설정' 긴 양식 중간에, 낮 스캔의
볼륨·스레드와 '볼륨마다 프로세스'는 설정 파일에만 있었다. 8·16·32 로 재 보는 것은
`smvwp_cli.py probe` 인데 README 에도 창에도 없었다.

- 서버 부하 창(옆 메뉴 '서버 부하 · 세기')에 지금 세기 알약과 '스캔 세기' 단추.
- 세기 창: 여섯 값, 4·8·16·32 단추, 이 장비 코어·볼륨 수, 밤·주말·낮 '동시 요청' 어림.
  계정이 한 볼륨에 몰려 있으면 동시 볼륨을 올려도 그 수까지만 - 실측(같은 디렉터리를 쪼개도
  안 빨라짐)이 정한 단위다.
- 재 보는 명령(probe) 한 줄과 복사.
- 저장은 파일을 다시 읽어 이 여섯 값만 바꾼다 - 그 사이 다른 창이 바꾼 설정을 덮지 않게.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import scan_speed


class LimitTests(unittest.TestCase):
    def test_limits_come_from_the_settings_ranges(self):
        self.assertEqual(scan_speed.limits("checkpoint_workers"), (1, 32))
        self.assertEqual(scan_speed.limits("nightly_parallel_accounts"), (1, 16))
        self.assertEqual(scan_speed.limits("daytime_walk_workers"), (1, 32))

    def test_presets_stay_inside_the_limit(self):
        low, high = scan_speed.limits("checkpoint_workers")
        self.assertEqual(scan_speed.PRESETS, (4, 8, 16, 32))
        self.assertTrue(all(low <= value <= high for value in scan_speed.PRESETS))


class ReachTests(unittest.TestCase):
    def test_volumes_cap_the_parallel_setting(self):
        reach = scan_speed.reach(parallel=8, workers=16, volumes=3)
        self.assertEqual((reach.volumes, reach.requests), (3, 48))

    def test_more_volumes_than_the_setting_use_the_setting(self):
        reach = scan_speed.reach(parallel=4, workers=8, volumes=10)
        self.assertEqual((reach.volumes, reach.requests), (4, 32))

    def test_unknown_volumes_use_the_setting(self):
        reach = scan_speed.reach(parallel=2, workers=8, volumes=0)
        self.assertEqual(reach.requests, 16)

    def test_volume_count_counts_enabled_accounts_by_volume(self):
        accounts = [config_module.Account(name="a", path="/v1/a"),
                    config_module.Account(name="b", path="/v1/b"),
                    config_module.Account(name="c", path="/v2/c"),
                    config_module.Account(name="off", path="/v3/x", enabled=False)]
        with patch("smvwp.paths.volume_key", side_effect=lambda path, source=None: Path(path).parts[1]):
            self.assertEqual(scan_speed.volume_count(accounts), 2)

    def test_weeknights_can_run_more_than_one_account_of_a_volume(self):
        accounts = [config_module.Account(name=name, path=f"/v1/{name}") for name in "abc"]
        accounts.append(config_module.Account(name="d", path="/v2/d"))
        with patch("smvwp.paths.volume_key", side_effect=lambda path, source=None: Path(path).parts[1]):
            self.assertEqual([scan_speed.lane_room(accounts, n) for n in (1, 2, 3)], [2, 3, 4])
        self.assertIn("night_volume_accounts", scan_speed.NUMBER_FIELDS)


class ProbeCommandTests(unittest.TestCase):
    def test_the_command_reads_only_and_quotes_the_path(self):
        line = scan_speed.probe_command("/proj/it's here")
        self.assertIn("smvwp_cli.py probe", line)
        self.assertIn("--path '/proj/it'\\''s here'", line)
        self.assertNotIn("rm ", line)


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        config_module.save_config(self.data_dir, self.config)

    def test_only_the_speed_values_change_and_others_saved_meanwhile_stay(self):
        other = config_module.load_config(self.data_dir)
        other.settings.sample_retention_days = 77      # 다른 창이 그 사이에 바꿈
        config_module.save_config(self.data_dir, other)

        scan_speed.apply(self.data_dir, {"checkpoint_workers": 16, "nightly_parallel_accounts": 4,
                                         "scan_in_processes": False})
        saved = config_module.load_config(self.data_dir).settings
        self.assertEqual((saved.checkpoint_workers, saved.nightly_parallel_accounts,
                          saved.scan_in_processes), (16, 4, False))
        self.assertEqual(saved.sample_retention_days, 77)

    def test_names_outside_the_speed_values_are_refused(self):
        with self.assertRaises(ValueError):
            scan_speed.apply(self.data_dir, {"sample_retention_days": 3})

    def test_out_of_range_is_refused_before_writing(self):
        with self.assertRaises(config_module.ConfigError):
            scan_speed.apply(self.data_dir, {"checkpoint_workers": 64})
        self.assertNotEqual(config_module.load_config(self.data_dir).settings.checkpoint_workers, 64)


def _gui_case():
    from tests.test_gui_smoke import _GuiCase

    return _GuiCase


class SpeedDialogTests(_gui_case()):
    def dialog(self, view_only=False):
        from smvwp.gui.speed_dialog import SpeedDialog

        dialog = SpeedDialog(self.data_dir, view_only=view_only)
        self.addCleanup(dialog.close)
        return dialog

    def test_it_shows_the_saved_values_and_the_machine(self):
        import os

        settings = config_module.load_config(self.data_dir).settings
        dialog = self.dialog()
        self.assertEqual(dialog.spins["checkpoint_workers"].value(), settings.checkpoint_workers)
        self.assertEqual(dialog.spins["weekend_parallel_accounts"].value(), settings.weekend_parallel_accounts)
        self.assertEqual(dialog.processes_check.isChecked(), settings.scan_in_processes)
        self.assertIn(str(os.cpu_count()), dialog.cores_chip.text())
        self.assertEqual(dialog.spins["checkpoint_workers"].maximum(), 32)

    def test_preset_buttons_set_the_threads(self):
        dialog = self.dialog()
        dialog.preset_buttons[32].click()
        self.assertEqual(dialog.spins["checkpoint_workers"].value(), 32)
        dialog.preset_buttons[4].click()
        self.assertEqual(dialog.spins["checkpoint_workers"].value(), 4)

    def test_the_reach_follows_the_values(self):
        dialog = self.dialog()
        dialog.spins["nightly_parallel_accounts"].setValue(1)
        dialog.spins["checkpoint_workers"].setValue(16)
        self.assertIn("16", dialog.reach_chips["night"].text())

    def test_a_weekend_runs_several_accounts_of_a_volume_too(self):
        """판 .24.1 부터 주말도 한 볼륨에 여러 계정이다 - 화면은 볼륨 수로만 세고 있었다."""

        config = config_module.load_config(self.data_dir)
        for name in ("x1", "x2", "x3"):
            folder = self.data_dir.parent / "more" / name
            folder.mkdir(parents=True)
            config_module.add_account(config, name, str(folder), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, config)
        with patch("smvwp.paths.volume_key", return_value="vol"):
            dialog = self.dialog()
            for name, value in (("nightly_parallel_accounts", 7), ("weekend_parallel_accounts", 7),
                                ("night_volume_accounts", 3)):
                dialog.spins[name].setValue(value)
            texts = {part: chip.text() for part, chip in dialog.reach_chips.items()}
        for part, lanes in (("night", 3), ("weekend", 3), ("day", 1)):
            self.assertIn(f" {lanes}갈래", texts[part])

    def test_saving_writes_the_values(self):
        dialog = self.dialog()
        dialog.spins["checkpoint_workers"].setValue(16)
        dialog.spins["daytime_walk_workers"].setValue(4)
        self.assertTrue(dialog.save())
        saved = config_module.load_config(self.data_dir).settings
        self.assertEqual((saved.checkpoint_workers, saved.daytime_walk_workers), (16, 4))

    def test_the_probe_line_uses_an_account_path_and_copies(self):
        from smvwp.qt.QtWidgets import QApplication

        dialog = self.dialog()
        account = config_module.load_config(self.data_dir).accounts[0]
        self.assertIn("probe", dialog.probe_line.text())
        self.assertIn(Path(account.path).name, dialog.probe_line.text())
        dialog.copy_btn.click()
        self.assertEqual(QApplication.clipboard().text(), dialog.probe_line.text())

    def test_the_load_guard_row_says_what_it_did_this_week(self):
        """부하 안전장치가 이레 동안 한 일 - 때마다 알약 하나 (`loadguard` 기록 파일)."""

        from smvwp import loadguard

        self.assertEqual([chip.text() for chip in self.dialog().guard_chips], ["멈춘 적 없음"])
        journal = loadguard.Journal(self.data_dir, "r1", host="m1")
        journal.write({"kind": "hold", "mode": "night", "level": "7x16", "top": "7x16"})
        journal.write({"kind": "down", "mode": "night", "from": "7x16", "to": "4x16", "top": "7x16"})
        journal.write({"kind": "hold", "mode": "day", "level": "4x8", "top": "4x8"})
        texts = [chip.text() for chip in self.dialog().guard_chips]
        self.assertEqual(texts, ["낮 멈춤 1 · 낮춤 0", "밤 멈춤 1 · 낮춤 1 · 4x16까지"])

    def test_view_only_cannot_save(self):
        dialog = self.dialog(view_only=True)
        self.assertFalse(dialog.save_btn.isEnabled())


class LoadWindowTests(_gui_case()):
    def test_the_load_window_shows_the_speed_and_opens_it(self):
        from smvwp.gui.load_dialog import LoadDialog
        from smvwp.gui.speed_dialog import SpeedDialog

        dialog = LoadDialog(self.data_dir, self.config)
        self.addCleanup(dialog.close)
        workers = self.config.settings.checkpoint_workers
        self.assertTrue(any(str(workers) in chip.text() for chip in dialog.speed_chips))
        opened = []
        with patch.object(SpeedDialog, "exec", lambda self: opened.append(self) or 0):
            dialog.speed_btn.click()
        self.assertEqual(len(opened), 1)

    def test_a_saved_change_reaches_the_main_window(self):
        from smvwp.gui.main_window import MainWindow
        from smvwp.gui.speed_dialog import SpeedDialog

        window = MainWindow(self.data_dir, self.config)
        self.addCleanup(window.close)

        def save_and_accept(dialog):
            dialog.spins["checkpoint_workers"].setValue(16)
            dialog.save()
            return 1

        from smvwp.gui.load_dialog import LoadDialog

        def open_speed(dialog):
            dialog.speed_btn.click()
            return 0

        with patch.object(SpeedDialog, "exec", save_and_accept), \
                patch.object(LoadDialog, "exec", open_speed):
            window._open_load_dialog()
        self.assertEqual(window._config.settings.checkpoint_workers, 16)

    def test_the_menu_says_where_the_speed_is(self):
        from smvwp import i18n

        self.assertIn("세기", i18n.t("shell.tool.load"))


if __name__ == "__main__":
    unittest.main()
