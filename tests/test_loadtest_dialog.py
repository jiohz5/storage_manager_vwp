"""부하 시험 창을 실제로 띄워 본다 (화면 없이) - 단계 줄, 3초마다 채우기, 끝난 뒤 추천 · 코드,
세기 창에 채워 열기, 서버 부하 창의 단추."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt5.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:  # pragma: no cover - PyQt5 없는 환경
    HAVE_QT = False

from smvwp import config as config_module, feedback, loadtest, scan_lock
from tests.test_loadtest import big_server, finished_result

_APP = None


def _app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
        from smvwp.gui import theme

        theme.apply(_APP)
    return _APP


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class LoadTestDialogTests(unittest.TestCase):
    def setUp(self):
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
        # 볼륨 둘로 고정 - 리눅스(CI)에서는 같은 임시 폴더의 두 계정이 한 볼륨으로 묶인다
        groups = patch("smvwp.loadtest.volume_groups", return_value=[[account.path] for account in accounts])
        groups.start()
        self.addCleanup(groups.stop)

    def dialog(self, **kwargs):
        from smvwp.gui.loadtest_dialog import LoadTestDialog

        dialog = LoadTestDialog(self.data_dir, self.config, **kwargs)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_a_row_for_the_base_and_each_strength(self):
        dialog = self.dialog()
        self.assertEqual(list(dialog.rows), [step.key for step in loadtest.plan_steps(self.config.settings, 2)])
        self.assertIn("낮 설정", dialog.rows["1x2"].label_chip.text())
        self.assertIn("밤 설정", dialog.rows["2x8"].label_chip.text())
        self.assertTrue(dialog.start_btn.isEnabled())
        self.assertIn("6단계", dialog.plan_chip.text())
        self.assertEqual(dialog.code_lines[0].text(), "")

    def test_samples_fill_the_running_row_and_the_end_fills_picks_and_code(self):
        dialog = self.dialog()
        dialog._on_event("phase", {"key": "1x8", "phase": "measure", "seconds": 40})
        dialog._on_event("sample", {"key": "1x8", "elapsed": 12, "seconds": 40, "sample": {
            "ours": 85.0, "rank": 2, "share": 40.0, "others": 10.0, "rtt": 3.1, "blocked_others": 0,
            "cpu_count": 32}})
        row = dialog.rows["1x8"]
        self.assertIn("12/40", row.state_chip.text())
        self.assertIn("우리 85%", row.values.texts())
        self.assertIn("top 2위 · 몫 40%", row.values.texts())
        self.assertEqual(row.label_chip.kind, "doing")
        self.assertTrue(row.bar.parts())

        result = finished_result()
        with patch.object(feedback, "note_codes") as noted:
            dialog._on_done(result)
        self.assertEqual(dialog.code_lines[0].text(), result.code_lines()[0])
        self.assertIn("1×8", dialog.day_chip.text())
        self.assertIn("2×16", dialog.night_chip.text())
        self.assertTrue(dialog.apply_btn.isEnabled())
        self.assertEqual(dialog.rows["1x8"].label_chip.kind, "done")
        self.assertIn("NFS↑", dialog.rows["1x8"].problems.texts())
        self.assertEqual(noted.call_args[0][1], result.code_lines())
        self.assertEqual(dialog.suggested_values(), {
            "daytime_parallel_volumes": 1, "daytime_walk_workers": 8, "nightly_parallel_accounts": 2,
            "weekend_parallel_accounts": 2, "checkpoint_workers": 16})

    def test_the_last_test_is_shown_when_the_window_opens(self):
        result = finished_result()
        result.host = "vwp01"
        result.finished_at = "2026-12-09T05:00:00+00:00"
        path = loadtest.result_path(self.data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result.to_dict(), ensure_ascii=False), encoding="utf-8")
        dialog = self.dialog()
        self.assertEqual(dialog.code_lines[1].text(), result.code_lines()[1])
        self.assertIn("vwp01", dialog.note.text())

    def test_no_start_while_a_scan_holds_the_lock(self):
        dialog = self.dialog()
        with patch.object(scan_lock, "is_locked", lambda data_dir: True), \
                patch.object(dialog._runner, "start") as started:
            dialog.start()
        started.assert_not_called()
        self.assertIn("상세 스캔", dialog.note.text())

    def test_a_view_only_window_cannot_start(self):
        dialog = self.dialog(view_only=True)
        self.assertFalse(dialog.start_btn.isEnabled())
        with patch.object(dialog._runner, "start") as started:
            dialog.start()
        started.assert_not_called()

    def test_the_picks_open_the_speed_window_filled_in_but_not_saved(self):
        from smvwp.gui.speed_dialog import SpeedDialog

        speed = SpeedDialog(self.data_dir, suggested={"checkpoint_workers": 16, "nightly_parallel_accounts": 2})
        self.addCleanup(speed.deleteLater)
        self.assertEqual(speed.spins["checkpoint_workers"].value(), 16)
        self.assertEqual(speed.spins["nightly_parallel_accounts"].value(), 2)
        self.assertIn("부하 시험", speed.note.text())
        self.assertEqual(config_module.load_config(self.data_dir).settings.checkpoint_workers,
                         config_module.Settings().checkpoint_workers)

    def test_code_lines_use_a_fixed_width_font_that_is_there(self):
        # 화면 글꼴(Pretendard)은 숫자 사이 x 를 × 로 그린다 - 코드 칸은 장비에 있는 고정폭 글꼴로
        from smvwp.gui import loadtest_dialog

        self.assertEqual(loadtest_dialog.code_family(["Pretendard", "Liberation Mono", "Consolas"]),
                         "Liberation Mono")
        self.assertEqual(loadtest_dialog.code_family(["Pretendard"]), "monospace")
        dialog = self.dialog()
        family = loadtest_dialog.code_family()
        for line in dialog.code_lines:
            self.assertIn(f'font-family: "{family}"', line.styleSheet())

    def test_this_servers_spec_as_chips_and_our_cpu_as_a_share_of_it(self):
        # 2026-12-09 "서버 전체 사양을 같이 - 이 부하가 어느 정도인지 감이 오게"
        with patch("smvwp.server_spec.read", return_value=big_server()) as read:
            dialog = self.dialog()
        self.assertEqual(sorted(read.call_args[0][0]), sorted(a.path for a in self.config.accounts))
        texts = [chip.text() for chip in dialog.spec_chips]
        self.assertEqual(texts, ["CPU 논리 80 · 물리 40", "메모리 384GB", "NFS v3 · 10Gb"])
        self.assertIn("Xeon Gold 6248R", dialog.spec_chips[0].toolTip())
        self.assertIn("실 장비", dialog.spec_chips[0].toolTip())
        self.assertIn("nconnect 1", dialog.spec_chips[2].toolTip())

        dialog._on_event("sample", {"key": "1x8", "elapsed": 3, "seconds": 40, "sample": {
            "ours": 190.0, "rank": 1, "share": 60.0, "others": 10.0, "rtt": 3.1, "blocked_others": 0,
            "cpu_count": 80}})
        ours = next(chip for chip in dialog.rows["1x8"].values.chips if chip.text().startswith("우리"))
        self.assertIn("1.9코어 - 서버 논리 CPU 80개의 2.4%", ours.toolTip())

    def test_three_code_lines_with_the_spec_two_for_an_old_result(self):
        dialog = self.dialog()
        result = finished_result()
        result.spec = big_server().to_dict()
        with patch.object(feedback, "note_codes"):
            dialog._on_done(result)
        lines = result.code_lines()
        self.assertEqual(len(dialog.code_lines), 3)
        self.assertEqual([edit.text() for edit in dialog.code_lines], lines)
        self.assertIn(" H2-40-80-", lines[1])
        self.assertTrue(all(not edit.isHidden() for edit in dialog.code_lines))
        dialog.show_result(finished_result())
        self.assertTrue(dialog.code_lines[2].isHidden())
        self.assertEqual(dialog.code_lines[1].text(), finished_result().code_lines()[1])

    def test_best_values_for_day_weeknight_and_weekend(self):
        # 2026-12-09 "낮과 밤(주말 포함)에 어느 것이 적절한지 베스트 수치도"
        dialog = self.dialog()
        self.assertEqual(dialog.best_rows["day"].texts(), ["시험 뒤에"])
        result = finished_result()
        result.spec = big_server().to_dict()
        result.current = {"day": "1x2", "night": "2x16", "weekend": "1x32"}
        result.steps.insert(0, loadtest.StepResult(key="1x2", lanes=1, workers=2, names=["day"], rate=1000.0,
                                                   ours=20.0, day="ok", night="ok"))
        result.steps.append(loadtest.StepResult(key="2x4", lanes=2, workers=4, names=["lanes"], rate=4000.0,
                                                ours=60.0, day="ok", night="ok"))
        dialog.show_result(result)
        day = dialog.best_rows["day"].texts()
        self.assertEqual(day[0], "1×8")
        for words in ("낮 동시 볼륨 1", "낮 계정 안 스레드 8", "2.3k/초", "지금 1×2의 2.3배", "우리 0.9코어 · 서버의 1.1%"):
            self.assertIn(words, day)
        night = dialog.best_rows["night"].texts()
        self.assertEqual(night[0], "2×16")
        for words in ("평일 밤 동시 볼륨 2", "계정 안 동시 작업 (밤) 16", "지금 설정 그대로"):
            self.assertIn(words, night)
        weekend = dialog.best_rows["weekend"].texts()
        self.assertEqual(weekend[0], "2×16")
        for words in ("주말 밤 동시 볼륨 2", "계정 안 동시 작업 (밤) 16", "지금 1×32: 과부하 뒤라 안 걸음"):
            self.assertIn(words, weekend)
        self.assertIn("2x4", dialog.rows)            # 볼륨 늘리기 줄도 보인다
        self.assertTrue(dialog.apply_btn.isEnabled())

    def test_more_volume_steps_get_rows_as_the_test_adds_them(self):
        dialog = self.dialog()
        self.assertIn("+볼륨 늘리기 1", dialog.plan_chip.text())
        dialog._on_event("added", {"index": 7, "step": loadtest.Step("2x4", 2, 4, ("lanes",))})
        self.assertIn("2x4", dialog.rows)
        self.assertIn("볼륨 늘리기", dialog.rows["2x4"].label_chip.text())
        with patch.object(scan_lock, "is_locked", return_value=False), patch.object(dialog._runner, "start"):
            dialog.start()
        self.assertNotIn("2x4", dialog.rows)         # 다시 걸면 지난 시험이 보탠 줄은 걷는다
        self.assertEqual(dialog.best_rows["night"].texts(), ["시험 뒤에"])

    def test_the_load_window_has_the_button(self):
        from smvwp.gui.load_dialog import LoadDialog

        with patch("smvwp.gui.load_dialog.LoadDialog._reload"), \
                patch("smvwp.gui.now_strip.NowReader.start"):
            dialog = LoadDialog(self.data_dir, self.config)
        self.addCleanup(dialog.close)
        self.addCleanup(dialog._now_timer.stop)
        self.assertEqual(dialog.loadtest_btn.text(), "부하 시험")


if __name__ == "__main__":
    unittest.main()
