"""백업 계정은 평일 낮에, 계정 설정의 '담기는 위치' 아래만, 새로 쓰인 것만 (2026-12-18, 판 .18.3).

사용자: "백업 계정 스캐닝 지침은 평일에 주간에 새로 생긴 dir 기준으로만 새로 스캐닝하게 함. 기준 백업 경로는
계정 설정에서 받아야 함. 그래서 평일 밤이건 주말이건 프로젝트 계정들 위주로 스캐닝해 주어야 함" ·
"백업 위치를 계정 설정에서 백업 계정 쪽에 담기는 위치를 잡아 줘야 할 듯 - 그래서 새로 쓰인 것만" ·
"계정 전체가 아니라 계정 설정에 담기는 위치를 줄 거야" · "이미 내 설정엔 그것이 없으니까 홈에서 계정 설정
가서 설정하라고 알려 줘야 할 듯".

- 계정 설정: 백업 계정에 담기는 위치들 (`Account.backup_roots`) - 계정 경로 아래만, 겹치면 하나로.
- 스캔: 백업 계정은 그 위치를 뿌리로만 깐다. 계정 전체로 깔아 둔 세대는 위치로 처음부터. 위치가 없으면
  재지 않는다 (밤 기록에 까닭). 낮 cron 은 그런 계정 때문에 빈 실행을 열지 않는다.
- 범위가 바뀐 첫 바퀴는 앞 바퀴와 견주지 않는다 (위치 밖이 모두 '줄었다' 가 되지 않게).
- 홈 '무엇부터 할까': 위치 없는 백업 계정마다 '계정 설정에서 적으세요' 줄, 안내 창에 '계정 설정 열기'.
- 밤 · 주말에 백업이 돌지 않는 것은 tests/test_night_reasons.py, 하루 한 바퀴는 tests/test_daily_pass.py.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import action_guide, detail_scan, i18n, nightly_scan, priority, scan_store
from smvwp import config as config_module
from tests.test_nightly_scan import FakeCommandRunner

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False


def _slash(path) -> str:
    return str(path).replace("\\", "/")


class _Accounts(unittest.TestCase):
    """프로젝트 하나 · 백업 계정 하나 (그 안에 담기는 곳 landing 과 옛 곳 old)."""

    def setUp(self):
        i18n.set_language("ko")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.data_dir = root / "data"
        detail_scan.reset_priority_prefix()
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_DU
        self.config.settings.detail_scan_weekend_through = False
        (root / "proj").mkdir()
        self.store_path = root / "store"
        for name in ("landing", "old"):
            (self.store_path / name).mkdir(parents=True)
        self.landing = _slash(self.store_path / "landing")
        self.old = _slash(self.store_path / "old")
        self.proj = config_module.add_account(self.config, "proj", str(root / "proj"), data_dir=self.data_dir)
        self.store = config_module.add_account(self.config, "store", str(self.store_path), data_dir=self.data_dir)
        config_module.set_account_kind(self.config, self.store.account_id, config_module.ACCOUNT_KIND_BACKUP)
        config_module.save_config(self.data_dir, self.config)


class ConfigTests(_Accounts):
    def test_roots_are_kept_and_survive_save_and_load(self):
        self.assertTrue(config_module.set_backup_roots(self.config, self.store.account_id, [self.landing]))
        config_module.save_config(self.data_dir, self.config)
        loaded = config_module.find_account(config_module.load_config(self.data_dir), self.store.account_id)
        self.assertEqual(loaded.backup_roots, [self.landing])
        self.assertFalse(config_module.set_backup_roots(self.config, self.store.account_id, [self.landing]),
                         "같으면 바뀐 것이 없다")

    def test_a_root_outside_the_account_is_refused(self):
        """다른 계정을 재게 되지 않게 - 계정 경로이거나 그 아래만."""

        with self.assertRaises(config_module.ConfigError):
            config_module.set_backup_roots(self.config, self.store.account_id, [_slash(self.proj.path)])
        with self.assertRaises(config_module.ConfigError):
            config_module.set_backup_roots(self.config, self.store.account_id, ["relative/landing"])
        self.assertEqual(self.store.backup_roots, [])

    def test_nested_repeated_and_blank_roots_become_one(self):
        config_module.set_backup_roots(self.config, self.store.account_id,
                                       ["", self.landing + "/", self.landing + "/2026", "  " + self.landing])
        self.assertEqual(self.store.backup_roots, [self.landing], "두 번 재지 않게")

    def test_only_a_backup_account_takes_roots_and_a_kind_change_drops_them(self):
        with self.assertRaises(config_module.ConfigError):
            config_module.set_backup_roots(self.config, self.proj.account_id, [_slash(self.proj.path)])
        config_module.set_backup_roots(self.config, self.store.account_id, [self.landing])
        config_module.set_account_kind(self.config, self.store.account_id, config_module.ACCOUNT_KIND_PROJECT)
        self.assertEqual(self.store.backup_roots, [])

    def test_scan_roots_is_none_for_projects_and_empty_for_a_backup_without_a_location(self):
        self.assertIsNone(nightly_scan.scan_roots(self.proj))
        self.assertEqual(nightly_scan.scan_roots(self.store), [])
        config_module.set_backup_roots(self.config, self.store.account_id, [self.landing])
        self.assertEqual(nightly_scan.scan_roots(self.store), [self.landing])


class ScopeTests(_Accounts):
    """밤 실행 - 낮 스캔을 꺼서 백업도 프로젝트 뒤에 돈다 (낮 기계를 거치지 않고 범위만 본다)."""

    def setUp(self):
        super().setUp()
        self.config.settings.daytime_scan = False
        self.runner = FakeCommandRunner()

    def night(self):
        tuesday_night = datetime(2026, 12, 15, 23, 0)
        with patch("smvwp.detail_scan.subprocess.run", side_effect=self.runner):
            return nightly_scan.run_nightly_scan(
                self.data_dir, self.config, triggered_by="cron", clock=lambda: tuesday_night,
                top_level_lister=lambda path: [_slash(Path(path) / "d1")])

    def store_paths(self):
        with scan_store.session(self.data_dir) as conn:
            seeded = scan_store.seeded_roots(conn, self.store.account_id, scan_store.BASELINE,
                                             scan_store.get_account_state(conn, self.store.account_id)
                                             .last_completed_generation)
            results = [row[0] for row in conn.execute(
                "SELECT path FROM baseline_results WHERE account_id = ?", (self.store.account_id,))]
        return seeded, results

    def du_targets(self):
        return [_slash(command[-1]) for command in self.runner.du_calls]

    def test_a_backup_account_is_read_only_under_its_location(self):
        """예전에는 계정 전체 (계정 바로 아래 폴더 모두) 를 깔았다."""

        config_module.set_backup_roots(self.config, self.store.account_id, [self.landing])
        self.night()
        seeded, results = self.store_paths()
        self.assertEqual(seeded, [self.landing])
        self.assertTrue(results)
        self.assertTrue(all(_slash(path).startswith(self.landing) for path in results), results)
        self.assertFalse([target for target in self.du_targets() if target.startswith(self.old)],
                         "담기는 위치 밖은 읽지 않는다")

    def test_a_generation_laid_out_for_the_whole_account_starts_again_under_the_location(self):
        """앞 판이 계정 전체로 깔아 두고 못 끝낸 세대 - 이어 재면 두 범위가 섞인다."""

        with scan_store.session(self.data_dir) as conn:
            generation = scan_store.get_account_state(conn, self.store.account_id).working_generation
            scan_store.seed_checkpoints(conn, self.store.account_id, scan_store.BASELINE, generation,
                                        [self.landing, self.old])
        config_module.set_backup_roots(self.config, self.store.account_id, [self.landing])
        self.night()
        seeded, _results = self.store_paths()
        self.assertEqual(seeded, [self.landing])
        self.assertFalse([target for target in self.du_targets() if target.startswith(self.old)])

    def test_the_first_pass_under_a_location_is_not_compared_with_the_whole_account(self):
        """계정 전체로 잰 앞 바퀴와 위치만 잰 바퀴를 견주면 위치 밖이 모두 '줄었다' 가 된다."""

        config_module.set_backup_roots(self.config, self.store.account_id, [self.landing])
        with patch.object(scan_store.changes, "record", return_value=0) as record:
            self.night()
        compared = {call.args[1] for call in record.call_args_list}
        self.assertIn(self.proj.account_id, compared)
        self.assertNotIn(self.store.account_id, compared)
        with scan_store.session(self.data_dir) as conn:
            scope = scan_store.get_meta(conn, nightly_scan.SCOPE_META + self.store.account_id)
        self.assertEqual(json.loads(scope), [self.landing])

    def test_a_backup_without_a_location_is_left_alone(self):
        self.night()
        with scan_store.session(self.data_dir) as conn:
            state = scan_store.get_account_state(conn, self.store.account_id)
        self.assertIsNone(state.last_completed_generation)
        self.assertFalse([target for target in self.du_targets() if target.startswith(_slash(self.store_path))])

    def test_a_rootless_backup_does_not_open_a_daytime_run(self):
        """낮 cron 은 매시 뜬다 - 위치 없는 백업 계정이 '잴 것' 으로 세어지면 매시 빈 실행이 열린다."""

        config_module.remove_account(self.config, self.proj.account_id)
        self.config.settings.daytime_scan = True
        tuesday_day = datetime(2026, 12, 15, 14, 0)
        summary = nightly_scan.run_nightly_scan(
            self.data_dir, self.config, triggered_by=nightly_scan.TRIGGER_DAYTIME, bypass_window=True,
            clock=lambda: tuesday_day, top_level_lister=lambda path: [])
        self.assertFalse(summary.started)
        self.assertIn("다 쟀습니다", summary.reason)


class HomeLineTests(_Accounts):
    def test_a_backup_without_a_location_is_a_line_to_set_it(self):
        plan = priority.build(rootless_backups=[("store", self.store.account_id)])
        self.assertEqual([(item.kind, item.level, item.account) for item in plan.actions],
                         [(priority.ACT_NO_ROOTS, priority.LEVEL_HIGH, "store")])
        action = plan.actions[0]
        line = action_guide.headline(action)
        self.assertIn("store", line)
        self.assertIn("계정 설정", line)
        guide = action_guide.build(action)
        self.assertEqual(len(guide.steps), 3)
        self.assertIn("계정 설정 열기", guide.steps[0])
        card = action_guide.card(action)
        self.assertEqual(card["chip"][0], "담기는 위치 없음")

    def test_the_dashboard_names_backups_without_a_location(self):
        from smvwp import dashboard

        with patch("smvwp.health.check_all", return_value=None):
            plan = dashboard._read_plan(self.data_dir, self.config, {})
        self.assertEqual([(item.kind, item.account_id) for item in plan.actions],
                         [(priority.ACT_NO_ROOTS, self.store.account_id)])
        config_module.set_backup_roots(self.config, self.store.account_id, [self.landing])
        with patch("smvwp.health.check_all", return_value=None):
            plan = dashboard._read_plan(self.data_dir, self.config, {})
        self.assertEqual(plan.actions, [], "적으면 줄이 사라진다")


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class AccountDialogTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.data_dir = root / "data"
        self.config = config_module.load_config(self.data_dir)
        (root / "store" / "landing").mkdir(parents=True)
        self.landing = _slash(root / "store" / "landing")
        self.store = config_module.add_account(self.config, "store", str(root / "store"), data_dir=self.data_dir)
        config_module.set_account_kind(self.config, self.store.account_id, config_module.ACCOUNT_KIND_BACKUP)
        config_module.save_config(self.data_dir, self.config)
        from smvwp.gui.account_dialog import AccountDialog

        self.dialog = AccountDialog(self.data_dir, self.config)
        self.addCleanup(self.dialog.close)

    def chip(self):
        from smvwp.gui.account_dialog import ACCOUNT_COL_BACKUP

        return self.dialog.account_table.cellWidget(0, ACCOUNT_COL_BACKUP)

    def test_a_backup_row_shows_its_location_pill(self):
        """백업 계정 줄의 '연결 백업' 칸은 비어 있었다 (연결은 프로젝트 쪽에서) - 이제 담기는 위치 알약."""

        chip = self.chip()
        self.assertEqual(chip.text(), "담기는 위치 없음")
        self.assertEqual(chip.property("tone"), "unset")
        self.assertIn("평일 낮", chip.toolTip())

    def test_writing_a_location_sets_it_and_the_pill_says_so(self):
        from tests.test_gui_smoke import _app

        asked = []
        changed = self.dialog.edit_roots(self.store.account_id,
                                         ask=lambda text: (asked.append(text) or self.landing + "\n", True))
        self.assertTrue(changed)
        self.assertTrue(_slash(asked[0]).startswith(_slash(self.store.path)), "빈 칸이 아니라 계정 경로로 시작")
        self.assertEqual(self.store.backup_roots, [self.landing])
        _app().processEvents()
        self.assertEqual(self.chip().text(), "담기는 위치 1곳")
        self.assertIn(self.landing, self.chip().toolTip())

    def test_a_location_outside_the_account_is_refused_with_a_message(self):
        with patch("smvwp.gui.account_dialog.QMessageBox.critical") as critical:
            changed = self.dialog.edit_roots(self.store.account_id, ask=lambda text: ("/elsewhere", True))
        self.assertFalse(changed)
        self.assertTrue(critical.called)
        self.assertEqual(self.store.backup_roots, [])

    def test_the_row_menu_can_set_the_location(self):
        menu = self.dialog.row_menu(self.store.account_id)
        self.assertIn("roots", [action.data() for action in menu.actions()])


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class GuideButtonTests(unittest.TestCase):
    def test_the_guide_opens_the_account_settings(self):
        from tests.test_gui_smoke import _app
        from smvwp.gui.account_detail_dialog import OPEN_SETTINGS
        from smvwp.gui.action_dialog import ActionDialog

        _app()
        i18n.set_language("ko")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            config = config_module.load_config(Path(tmp))
            action = priority.Action(kind=priority.ACT_NO_ROOTS, level=priority.LEVEL_HIGH,
                                     account="store", account_id="s1")
            with patch("smvwp.gui.account_detail_dialog.DetailReader.run_async", lambda self, account_id: True):
                dialog = ActionDialog(Path(tmp), lambda: config, action=action)
                dialog.show()
                _app().processEvents()
                self.assertTrue(dialog.settings_btn.isVisible())
                self.assertEqual(dialog.settings_btn.text(), "계정 설정 열기")
                self.assertFalse(dialog.tree_btn.isVisible())
                self.assertFalse(dialog.scan_btn.isVisible())
                asked = []
                dialog.open_requested.connect(lambda kind, account_id: asked.append((kind, account_id)))
                dialog.settings_btn.click()
                dialog.close()
        self.assertEqual(asked, [(OPEN_SETTINGS, "s1")])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
