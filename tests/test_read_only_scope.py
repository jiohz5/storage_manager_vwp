"""보기 전용으로 띄우기, 계정 일부만 띄우기 (2026-12-07 사용자 요청).

## 보기 전용

데이터 폴더에 쓸 수 없는 사람도 창을 볼 수 있어야 한다. 창은 원래 그런 사람을 알아보고
보기 전용으로 뜨게 되어 있었는데(`MainWindow(view_only=None)`), 그 앞의 설정 읽기가
`paths.ensure_writable` 부터 불러 "데이터 디렉터리에 쓸 수 없습니다" 로 **창이 아예 뜨지
않았다.** 이제 쓸 수 없으면 저절로, 또는 `gui --readonly` 로 보기 전용이 되고, 그 창은
설정을 읽기만 하고(없는 설정을 만들거나 고쳐 쓰지 않는다) 사용 기록도 남기지 않는다.

## 계정 일부만

`gui --accounts proj_a,proj_b` 나 `gui --userset cae` (세트는 `usersets.conf`). 고른 창은
보기 전용이다 - 고른 계정만으로 설정을 저장하면 나머지가 지워진다 (`save_config` 가 막는다).
결과 파일은 전체 계정의 지문으로 맞춰 보고 고른 계정 것만 남긴다 - 그래서 DB 를 열지 않는다.
"""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import config as config_module
from smvwp import dashboard, home_view, paths, scan_status, scan_view, scope, store, tiers, usage_log

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - PyQt5 없는 환경
    HAVE_QT = False


def _refuse(data_dir):
    raise paths.DataDirError(f"데이터 디렉터리에 쓸 수 없습니다: {data_dir}")


def _sample(account_id, pct, at):
    total = 10 ** 10
    return store.SampleRecord(
        account_id=account_id, collected_at=at.isoformat(), ok=True,
        filesystem="nfs4", mount_point="/ifs", total_kb=total,
        used_kb=int(total * pct / 100), avail_kb=total - int(total * pct / 100),
        byte_pct=pct, byte_tier=tiers.classify(pct), overall_tier=tiers.classify(pct),
    )


class _Folder(unittest.TestCase):
    """계정 넷 (proj_a, proj_b, cae_x, bak) 이 든 데이터 폴더와 빈 홈."""

    NAMES = ("proj_a", "proj_b", "cae_x", "bak")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.data_dir = self.root / "data"
        self.config = config_module.load_config(self.data_dir)
        for name in self.NAMES:
            (self.root / name).mkdir()
            config_module.add_account(self.config, name, str(self.root / name), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)
        # `gui` 의 앞부분은 프로세스 전체를 보기 전용으로 바꾼다 - 다음 시험에 남기지 않는다.
        self.addCleanup(config_module.set_read_only, False)
        self.addCleanup(usage_log.set_enabled, True)

    def ids(self, *names):
        return [account.account_id for account in self.config.accounts if account.name in names]

    def config_text(self):
        return config_module.config_file(self.data_dir).read_text(encoding="utf-8")


class ReadOnlySettingsTests(_Folder):
    def test_settings_are_read_from_a_folder_nobody_here_can_write(self):
        """예전: `load_config` 가 `ensure_writable` 부터 불러 창이 아예 안 떴다."""

        with patch("smvwp.paths.ensure_writable", side_effect=_refuse):
            config = config_module.load_config(self.data_dir, read_only=True)
        self.assertEqual([a.name for a in config.accounts], list(self.NAMES))

    def test_reading_never_rewrites_the_file(self):
        """고칠 것(빠진 id)이 있어도 보기 전용은 쓰지 않는다 - 쓸 수 있는 사람의 창이 고친다."""

        path = config_module.config_file(self.data_dir)
        text = self.config_text().replace(self.config.accounts[0].account_id, "")
        path.write_text(text, encoding="utf-8")
        with patch("smvwp.config.save_config") as save:
            config = config_module.load_config(self.data_dir, read_only=True)
        save.assert_not_called()
        self.assertEqual(self.config_text(), text)
        self.assertTrue(config.accounts[0].account_id, "읽은 쪽에는 id 가 채워진다")

    def test_a_missing_file_is_not_created(self):
        empty = self.root / "empty"
        with self.assertRaises(config_module.ConfigError) as caught:
            config_module.load_config(empty, read_only=True)
        self.assertFalse(config_module.config_file(empty).exists())
        self.assertIn("보기 전용", str(caught.exception))

    def test_switching_the_whole_process_to_read_only(self):
        """창이 연 다른 창(스캔 세기 등)도 `load_config` 를 부른다 - 하나하나 넘기지 않는다."""

        config_module.set_read_only(True)
        with patch("smvwp.paths.ensure_writable", side_effect=_refuse):
            self.assertEqual(len(config_module.load_config(self.data_dir).accounts), 4)
        config_module.set_read_only(False)
        with patch("smvwp.paths.ensure_writable", side_effect=_refuse):
            with self.assertRaises(paths.DataDirError):
                config_module.load_config(self.data_dir)

    def test_saving_to_a_folder_nobody_here_can_write_is_a_config_error(self):
        """화면의 저장들은 `ConfigError` 만 받는다 - 언어 바꾸기가 처리 안 된 오류로 끝났다."""

        with patch("smvwp.paths.ensure_writable", side_effect=_refuse):
            with self.assertRaises(config_module.ConfigError):
                config_module.save_config(self.data_dir, self.config)

    def test_a_read_only_process_does_not_save(self):
        config_module.set_read_only(True)
        before = self.config_text()
        self.config.settings.language = "en"
        with self.assertRaises(config_module.ConfigError) as caught:
            config_module.save_config(self.data_dir, self.config)
        self.assertIn("보기 전용", str(caught.exception))
        self.assertEqual(self.config_text(), before)


class UsersetFileTests(_Folder):
    def write_sets(self, where, text):
        where.mkdir(parents=True, exist_ok=True)
        (where / scope.USERSETS_FILE).write_text(text, encoding="utf-8")

    def test_one_set_per_line(self):
        sets = scope.parse_usersets(
            "# 설명\n"
            "cae: proj_a, cae_*   # 뒤 설명\n"
            "\n"
            "backup = bak\n"
            "both: proj_a proj_b\n"
            "cae: bak\n"
            "이름 없는 줄\n"
        )
        self.assertEqual(sets, {"cae": ["proj_a", "cae_*", "bak"], "backup": ["bak"],
                                "both": ["proj_a", "proj_b"]})

    def test_my_own_set_wins_over_the_shared_one(self):
        self.write_sets(self.data_dir, "cae: proj_a\nshared: bak\n")
        self.write_sets(paths.pointer_dir(self.home), "cae: cae_x\n")
        sets = scope.read_usersets(self.data_dir, home=self.home)
        self.assertEqual(sets["cae"][0], ["cae_x"])
        self.assertEqual(sets["shared"][0], ["bak"])

    def test_choosing_by_set_name(self):
        self.write_sets(self.data_dir, "cae: cae_*, proj_b\n")
        chosen = scope.choose(self.config, self.data_dir, userset="cae", home=self.home)
        self.assertEqual([a.name for a in chosen.accounts], ["proj_b", "cae_x"], "설정 순서")
        self.assertEqual(chosen.label, "cae")

    def test_an_unknown_set_lists_the_known_ones(self):
        self.write_sets(self.data_dir, "cae: cae_x\nbackup: bak\n")
        with self.assertRaises(scope.ScopeError) as caught:
            scope.choose(self.config, self.data_dir, userset="nope", home=self.home)
        self.assertIn("backup, cae", str(caught.exception))

    def test_the_listing_shows_what_each_set_picks(self):
        self.write_sets(self.data_dir, "cae: cae_x, ghost\n")
        text = "\n".join(scope.listing(self.config, self.data_dir, home=self.home))
        self.assertIn("[cae] 계정 1개", text)
        self.assertIn("ghost", text)
        self.assertIn("--userset", text)


class ChooseAccountsTests(_Folder):
    def test_by_name_id_path_and_pattern(self):
        target = self.config.accounts[3]
        chosen = scope.choose(self.config, self.data_dir,
                              names=["PROJ_A", f"{target.account_id}", "cae_?", str(self.root / "proj_b") + "/"],
                              home=self.home)
        self.assertEqual([a.name for a in chosen.accounts], list(self.NAMES))
        self.assertEqual(chosen.unknown, [])

    def test_commas_and_repeats(self):
        chosen = scope.choose(self.config, self.data_dir, names=["proj_a,bak", "bak ghost"], home=self.home)
        self.assertEqual([a.name for a in chosen.accounts], ["proj_a", "bak"])
        self.assertEqual(chosen.unknown, ["ghost"])

    def test_nothing_given_means_every_account(self):
        self.assertIsNone(scope.choose(self.config, self.data_dir, names=[], home=self.home))

    def test_nothing_matching_says_which_accounts_exist(self):
        with self.assertRaises(scope.ScopeError) as caught:
            scope.choose(self.config, self.data_dir, names=["ghost"], home=self.home)
        self.assertIn("proj_a", str(caught.exception))


class NarrowedConfigTests(_Folder):
    def narrowed(self, *names):
        return scope.narrow(self.config, scope.choose(self.config, self.data_dir, names=list(names),
                                                      home=self.home))

    def test_a_narrowed_config_is_never_saved(self):
        """고른 계정만으로 저장하면 나머지 계정이 파일에서 사라진다."""

        before = self.config_text()
        narrowed = self.narrowed("proj_a")
        with self.assertRaises(config_module.ConfigError):
            config_module.save_config(self.data_dir, narrowed)
        self.assertEqual(self.config_text(), before)

    def test_the_result_files_still_match(self):
        """창이 결과 파일을 버리면 홈마다 DB 를 연다 - 고른 창이 느려지고 잠금을 다툰다."""

        narrowed = self.narrowed("proj_a", "cae_x")
        self.assertEqual(home_view.fingerprint(narrowed), home_view.fingerprint(self.config))


class NarrowedResultFileTests(_Folder):
    def setUp(self):
        super().setUp()
        now = datetime.now(timezone.utc)
        rows = [_sample(account.account_id, 70.0 + index, now - timedelta(hours=hours))
                for hours in range(6, -1, -1) for index, account in enumerate(self.config.accounts)]
        with store.session(self.data_dir) as conn:
            store.insert_samples(conn, rows)
        home_view.write(self.data_dir, self.config)
        self.narrowed = scope.narrow(self.config, scope.choose(
            self.config, self.data_dir, names=["proj_b", "bak"], home=self.home))

    def test_the_home_shows_only_the_chosen_accounts(self):
        with patch("smvwp.dashboard.read_dashboard", side_effect=AssertionError("DB 를 열었다")):
            data = home_view.load(self.data_dir, self.narrowed)
        self.assertEqual(set(data.samples), set(self.ids("proj_b", "bak")))
        self.assertLessEqual(set(data.trends), set(self.ids("proj_b", "bak")))
        self.assertLessEqual(set(data.forecasts), set(self.ids("proj_b", "bak")))

    def test_the_plan_keeps_only_lines_about_the_chosen_accounts(self):
        from smvwp import priority

        chosen, other = self.ids("proj_b")[0], self.ids("proj_a")[0]
        plan = priority.Plan(
            actions=[priority.Action(kind="usage", level=2, account="proj_a", account_id=other),
                     priority.Action(kind="usage", level=2, account="proj_b", account_id=chosen),
                     priority.Action(kind="usage", level=2, account="proj_a", account_id=other,
                                     shared=[("proj_a", other, 0, 0), ("proj_b", chosen, 0, 0)])],
            accounts_without_scan=["proj_a", "bak"],
        )
        data = scope.narrow_home(dashboard.DashboardData(plan=plan), self.narrowed)
        self.assertEqual([item.account_id for item in data.plan.actions], [chosen, other],
                         "같은 스토리지를 쓰는 줄은 남긴다")
        self.assertEqual(data.plan.accounts_without_scan, ["bak"])

    def test_the_scan_status_shows_only_the_chosen_accounts(self):
        def entry(account):
            return scan_status.AccountScanSnapshot(
                account_id=account.account_id, account_name=account.name,
                last_completed_generation=None, top_paths=[], growth=[], pending_baseline_count=0)

        snapshot = scan_status.StatusSnapshot(
            is_running=False, window_description="", latest_run=None,
            accounts=[entry(account) for account in self.config.accounts])
        scan_view.write(self.data_dir, self.config, snapshot)
        read = scan_view.read(self.data_dir, self.narrowed)
        self.assertIsNotNone(read, "전체 계정이 쓴 파일을 그대로 믿는다")
        self.assertEqual([item.account_name for item in read.accounts], ["proj_b", "bak"])

    def test_an_unnarrowed_window_is_untouched(self):
        data = home_view.read(self.data_dir, self.config)
        self.assertEqual(set(data.samples), set(self.ids(*self.NAMES)))

    def test_a_narrowed_config_never_writes_a_result_file(self):
        """전체 계정의 지문에 고른 계정 것만 담으면 남의 창이 빠진 계정을 못 본다."""

        before = home_view.view_path(self.data_dir).read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            home_view.write(self.data_dir, self.narrowed)
        with self.assertRaises(ValueError):
            scan_view.write(self.data_dir, self.narrowed)
        self.assertEqual(home_view.view_path(self.data_dir).read_text(encoding="utf-8"), before)


class UsageLogSwitchTests(unittest.TestCase):
    def test_a_read_only_window_leaves_no_usage_rows(self):
        """사용 기록은 스캔 DB 에 쓴다 - 보기 전용 창이 남의 읽기를 막을 까닭이 없다."""

        self.addCleanup(usage_log.set_enabled, True)
        usage_log.set_enabled(False)
        with patch.object(usage_log, "_pending") as pending, \
                patch.object(usage_log, "_insert") as insert:
            usage_log.record_soon(Path("."), usage_log.GUI_OPENED)
            self.assertFalse(usage_log.record(Path("."), usage_log.GUI_OPENED))
        pending.put.assert_not_called()
        insert.assert_not_called()


class GuiStartTests(_Folder):
    """`gui` 의 앞부분 - 데이터 폴더를 정한 다음 무엇으로 창을 띄울지 (Qt 없이)."""

    def start(self, *argv, writable=True):
        import smvwp_cli

        args = smvwp_cli.build_parser().parse_args(["gui", *argv])
        patcher = (patch("smvwp.paths.ensure_writable", side_effect=_refuse) if not writable
                   else patch("smvwp.paths.ensure_writable"))
        out = io.StringIO()
        with patcher, redirect_stdout(out):
            start = smvwp_cli.gui_start(args, self.data_dir, home=self.home)
        return start, out.getvalue()

    def test_the_readonly_spellings(self):
        import smvwp_cli

        parser = smvwp_cli.build_parser()
        for flag in ("--readonly", "--read-only", "--view-only"):
            self.assertTrue(parser.parse_args(["gui", flag]).view_only, flag)
        args = parser.parse_args(["gui", "--accounts", "a,b", "--accounts", "c", "--userset", "cae"])
        self.assertEqual(args.accounts, ["a,b", "c"])
        self.assertEqual(args.userset, "cae")

    def test_a_folder_nobody_here_can_write_opens_view_only(self):
        start, said = self.start(writable=False)
        self.assertTrue(start.view_only)
        self.assertFalse(start.writable)
        self.assertEqual(len(start.config.accounts), 4)
        self.assertIn("보기 전용", said)
        self.assertEqual(start.log_dir, paths.pointer_dir(self.home), "기록은 내 홈에")

    def test_a_writable_folder_opens_as_before(self):
        start, _ = self.start()
        self.assertFalse(start.view_only)
        self.assertEqual(start.log_dir, self.data_dir)
        self.assertFalse(config_module.is_read_only())

    def test_asking_for_readonly_on_a_writable_folder(self):
        start, _ = self.start("--readonly")
        self.assertTrue(start.view_only)
        self.assertTrue(config_module.is_read_only(), "설정도 쓰지 않는다")
        self.assertEqual(start.log_dir, self.data_dir, "기록은 그대로 데이터 폴더에 (diagnose 가 모은다)")

    def test_choosing_accounts_opens_a_narrowed_view_only_window(self):
        start, said = self.start("--accounts", "proj_a,ghost")
        self.assertTrue(start.view_only)
        self.assertEqual([a.name for a in start.config.accounts], ["proj_a"])
        self.assertEqual(len(start.config.all_accounts), 4)
        self.assertIn("ghost", said)

    def test_choosing_by_set(self):
        (self.data_dir / scope.USERSETS_FILE).write_text("cae: cae_x, bak\n", encoding="utf-8")
        start, _ = self.start("--userset", "cae", writable=False)
        self.assertEqual([a.name for a in start.config.accounts], ["cae_x", "bak"])
        self.assertEqual(start.config.scope_label, "cae")

    def test_a_bad_choice_stops_before_the_window(self):
        with self.assertRaises(scope.ScopeError):
            self.start("--userset", "nope")

    def pick_folder(self, folder):
        import smvwp_cli

        with patch("smvwp.paths.resolve_data_dir", return_value=None), \
                patch.object(smvwp_cli, "_prompt_for_data_dir_gui", return_value=folder), \
                patch("smvwp.paths.ensure_writable", side_effect=_refuse), \
                patch("smvwp.paths.remember_data_dir") as remember:
            return smvwp_cli._resolve_data_dir_interactive(None), remember

    def test_picking_a_shared_folder_nobody_here_can_write(self):
        """처음 띄우는 사람이 쓸 수 없는 공용 폴더를 골라도 설정이 있으면 보기 전용으로 본다."""

        chosen, remember = self.pick_folder(self.data_dir)
        self.assertEqual(chosen, self.data_dir)
        remember.assert_called_once()

    def test_picking_an_empty_folder_nobody_here_can_write(self):
        with self.assertRaises(paths.DataDirError):
            self.pick_folder(self.root / "empty")


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class ViewOnlyWindowTests(_Folder):
    def setUp(self):
        super().setUp()
        from tests.support import drop_new_windows, top_level_windows
        from tests.test_gui_smoke import _BACKGROUND, _app

        _app()
        self.addCleanup(drop_new_windows, top_level_windows())
        for target in _BACKGROUND:
            patcher = patch(target, lambda *args, **kwargs: None)
            patcher.start()
            self.addCleanup(patcher.stop)

    def window(self, config, **kwargs):
        from smvwp.gui.main_window import MainWindow

        window = MainWindow(self.data_dir, config, **kwargs)
        self.addCleanup(window.close)
        return window

    def test_a_narrowed_window_says_whose_accounts_it_shows(self):
        narrowed = scope.narrow(self.config, scope.Scope(
            label="cae", accounts=[a for a in self.config.accounts if a.name in ("cae_x", "bak")]))
        window = self.window(narrowed, view_only=True)
        self.assertIn("cae", window.windowTitle())
        self.assertIn("2", window.windowTitle())
        self.assertIn("cae", window.status_bar_label.text())

    def test_a_view_only_title_says_so(self):
        window = self.window(self.config, view_only=True)
        self.assertIn("보기 전용", window.windowTitle())
        self.assertNotIn("보기 전용", self.window(self.config, view_only=False).windowTitle())

    def test_the_account_dialog_does_not_open(self):
        window = self.window(self.config, view_only=True)
        with patch("smvwp.gui.main_window.AccountDialog") as dialog, \
                patch.object(window.toast, "show_text") as toast:
            window._open_account_dialog()
        dialog.assert_not_called()
        toast.assert_called_once()

    def test_no_first_run_guide_or_usage_row(self):
        """계정 없는 보기 전용 창이 '계정 등록하기' 를 권하면 저장에서 막힌다."""

        empty = config_module.AppConfig(settings=self.config.settings, accounts=[])
        window = self.window(empty, view_only=True)
        # 계정관리 창도 막는다 - 안내가 뜨면 '계정 등록하기' 로 모달이 떠 시험이 멈춘다.
        with patch("smvwp.gui.main_window.FirstRunDialog") as guide, \
                patch("smvwp.gui.main_window.AccountDialog"), \
                patch("smvwp.usage_log.record_soon") as record:
            window.show_first_run_if_needed()
        guide.assert_not_called()
        record.assert_not_called()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
