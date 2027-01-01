"""지금 잴 계정을 골라 돌리기 (2026-12-24, 판 .24.2).

사용자 "지금 낮 스캔을 수동 실행해도 뭔지 모르겠음 - 타겟을 잡아서 실행하게 하던 거". '지금 실행' 은 낮 스캔과 같은 줄로
모든 계정을 돌았다 - 낮은 백업이 먼저라 프로젝트를 보려고 눌러도 백업부터 쟀다.

- 실행: 고른 계정만 고른 차례로 (낮), 밤이면 고른 것 먼저 · 나머지도.
- 어림: 지금 세기로 언제쯤 끝나나, 창이 먼저 닫히면 무엇이 남나.
- 화면: 고르는 창, 단추, 도는 낮 스캔을 비키게."""

import importlib
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import config as config_module, i18n, nightly_scan, pick_scan, scan_lock, scan_overview, scan_store
from smvwp.scan_store import run_accounts as journal

DAY = datetime(2026, 12, 22, 10, 0)      # 화요일 낮
NIGHT = datetime(2026, 12, 22, 23, 0)
BACKUP, PROJECT = config_module.ACCOUNT_KIND_BACKUP, config_module.ACCOUNT_KIND_PROJECT


class RunOnlyTests(unittest.TestCase):
    """`run_nightly_scan(only=)` - 진짜 폴더를 진짜로 잰다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data_dir = self.root / "data"
        self.config = config_module.load_config(self.data_dir)
        settings = self.config.settings
        settings.scan_engine = "python"
        settings.daytime_parallel_volumes = settings.nightly_parallel_accounts = 1
        self.ids = {}
        for name, kind in (("pa", PROJECT), ("pb", PROJECT), ("pc", PROJECT), ("bk", BACKUP)):
            (self.root / name / "in").mkdir(parents=True)
            (self.root / name / "in" / "f").write_bytes(b"0" * 3000)
            account = config_module.add_account(self.config, name, str(self.root / name), data_dir=self.data_dir)
            account.kind = kind
            if kind == BACKUP:
                account.backup_roots = [str(self.root / name / "in")]
            self.ids[name] = account.account_id

    def scan(self, names=(), now=DAY, **kwargs):
        values = dict(clock=lambda: now, triggered_by="gui", bypass_window=True, baseline_warmup_seconds=0.0)
        values.update(kwargs)
        return nightly_scan.run_nightly_scan(self.data_dir, self.config, only=[self.ids[name] for name in names], **values)

    def journal(self, run_id):
        with scan_store.session(self.data_dir) as conn:
            return [(row["account_name"], row["status"], row["reason"]) for row in journal.rows(conn, run_id)], \
                dict(scan_store.run_by_id(conn, run_id))

    def names(self, summary):
        return [(item.account_name, item.baseline_status) for item in summary.accounts]

    def test_by_day_only_the_picked_accounts_run_in_the_picked_order(self):
        summary = self.scan(["pc", "bk", "pa"])
        self.assertEqual(self.names(summary), [("pc", "done"), ("bk", "done"), ("pa", "done")])
        self.assertTrue(summary.daytime, "낮에는 낮 세기로")
        self.assertEqual(summary.picked, 3)
        rows, run = self.journal(summary.run_id)
        self.assertEqual(rows, [("pc", "done", "picked"), ("bk", "done", "picked"), ("pa", "done", "picked")])
        self.assertEqual((run["picked"], run["mode"], run["status"]), (3, "day", "completed"))

    def test_without_a_pick_the_day_still_measures_backups_first(self):
        """고르지 않으면 예전 그대로 - 낮은 백업이 먼저다."""

        self.assertEqual(self.names(self.scan())[0], ("bk", "done"))

    def test_picking_an_account_measured_today_measures_it_again(self):
        self.scan(["pa"])
        self.assertEqual(self.names(self.scan(["pa"])), [("pa", "done")])
        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(scan_store.get_account_state(conn, self.ids["pa"]).last_completed_generation, 2)

    def test_at_night_the_picked_go_first_and_the_rest_follow(self):
        """밤을 고른 것만으로 끝내지 않는다 - 이 밤에 이미 끝낸 것은 다시 재지 않고."""

        self.scan(["pb"], now=NIGHT)      # pb 를 먼저, 나머지도 (백업은 그 뒤에) - 모두 끝난다
        summary = self.scan(["pc"], now=NIGHT + timedelta(minutes=30))
        self.assertEqual(self.names(summary)[-1], ("pc", "done"))
        self.assertEqual({name for name, status in self.names(summary) if status == "skipped"}, {"pa", "pb", "bk"})
        with scan_store.session(self.data_dir) as conn:
            first = [row["account_name"] for row in journal.rows(conn, conn.execute(
                "SELECT run_id FROM scan_runs ORDER BY started_at LIMIT 1").fetchone()[0])]
        self.assertEqual(first[0], "pb")
        self.assertEqual(set(first), {"pa", "pb", "pc", "bk"})

    def test_a_pick_that_is_not_scanned_starts_nothing(self):
        config_module.enabled_accounts(self.config)[0].enabled = False
        summary = self.scan(["pa"])
        self.assertFalse(summary.started)
        self.assertIn("고른 계정이", summary.reason)
        self.assertFalse(scan_lock.is_locked(self.data_dir))

    def test_in_lanes_too(self):
        self.config.settings.daytime_parallel_volumes = 3
        with patch.object(nightly_scan.paths, "volume_key", side_effect=lambda path, source=None: Path(path).name):
            summary = self.scan(["pb", "pa"])
        self.assertEqual(sorted(self.names(summary)), [("pa", "done"), ("pb", "done")])

    def test_the_command_line_takes_names(self):
        import smvwp_cli

        config_module.save_config(self.data_dir, self.config)
        with patch.object(smvwp_cli, "scan_logging"), patch.object(nightly_scan, "run_nightly_scan") as run:
            run.return_value = nightly_scan.RunSummary(started=False, status="not_started", reason="시험")
            parser = smvwp_cli.build_parser()
            args = parser.parse_args(["scan", "--data-dir", str(self.data_dir), "--account", "pb", "--account", "pa"])
            self.assertEqual(smvwp_cli.command_scan(args), 0)
            self.assertEqual(run.call_args.kwargs["only"], [self.ids["pb"], self.ids["pa"]])
            self.assertTrue(run.call_args.kwargs["bypass_window"], "고른 계정은 지금 잰다")
            args = parser.parse_args(["scan", "--data-dir", str(self.data_dir), "--account", "없는것"])
            self.assertEqual(smvwp_cli.command_scan(args), 1)


def _overview(*items):
    """`(이름, 상태, 며칠 전, 잰 몫, 한 바퀴 시간)`."""

    accounts = []
    for name, state, days, fraction, hours in items:
        accounts.append(scan_overview.AccountCoverage(
            account_id=name, name=name, state=state, done_dirs=int(100 * fraction), total_dirs=100,
            last_completed_at=DAY - timedelta(days=days) if days is not None else None,
            work_seconds=hours * 3600 * (1 - fraction), full_seconds=hours * 3600))
    return SimpleNamespace(accounts=accounts, now=DAY)


class _Choices(unittest.TestCase):
    ITEMS = (("old", scan_overview.WAITING, 9, 0.0, 1.0), ("half", scan_overview.DOING, 5, 0.5, 2.0),
             ("fresh", scan_overview.DONE, 1, 1.0, 0.5), ("gone", scan_overview.UNSEEN, 3, 0.0, 1.0),
             ("bk", scan_overview.WAITING, 20, 0.0, 6.0), ("nowhere", scan_overview.WAITING, 2, 0.0, 1.0))

    def setUp(self):
        i18n.set_language("ko")
        patcher = patch.object(nightly_scan.paths, "volume_key",
                               side_effect=lambda path, source=None: Path(path).parts[1])
        patcher.start()
        self.addCleanup(patcher.stop)
        settings = config_module.Settings()
        settings.checkpoint_workers, settings.daytime_walk_workers = 16, 8
        settings.daytime_parallel_volumes, settings.nightly_parallel_accounts = 2, 7
        self.config = config_module.AppConfig(settings, [
            config_module.Account(name=name, path=f"/v{index}/{name}", account_id=name,
                                  kind=BACKUP if name in ("bk", "nowhere") else PROJECT,
                                  backup_roots=["/v4/bk/in"] if name == "bk" else [])
            for index, (name, *_rest) in enumerate(self.ITEMS)])
        self.overview = _overview(*self.ITEMS)

    def choices(self, now=DAY):
        return pick_scan.choices(self.overview, self.config, now)

    def chosen(self, *names, now=DAY):
        by_id = {choice.account_id: choice for choice in self.choices(now)}
        return [by_id[name] for name in names]


class ChoiceTests(_Choices):
    def test_the_oldest_projects_come_first_backups_last(self):
        self.assertEqual([choice.name for choice in self.choices()], ["old", "half", "gone", "fresh", "bk", "nowhere"])
        self.assertEqual(pick_scan.oldest(self.choices(), 2), ["old", "half"])
        self.assertEqual(pick_scan.unfinished(self.choices()), ["half"])

    def test_what_cannot_be_measured_says_so(self):
        by_id = {choice.name: choice for choice in self.choices()}
        self.assertEqual(by_id["nowhere"].blocked, pick_scan.BLOCK_NO_ROOTS)
        self.assertEqual((by_id["bk"].blocked, by_id["gone"].unseen, by_id["old"].unseen), ("", True, False))

    def test_the_time_is_for_the_strength_it_will_run_at(self):
        """낮은 스레드가 절반이라 두 배로, 하다 만 것은 남은 만큼만. 밤이면 밤 세기로."""

        day = {choice.name: round(choice.seconds / 3600, 2) for choice in self.choices()}
        self.assertEqual((day["old"], day["half"], day["fresh"]), (2.0, 2.0, 1.0))
        night = {choice.name: round(choice.seconds / 3600, 2) for choice in self.choices(NIGHT)}
        self.assertEqual((night["old"], night["half"]), (1.0, 1.0))

    def test_when_it_will_be_done(self):
        picked = self.chosen("old", "half", "fresh")
        result = pick_scan.estimate(picked, self.config.settings, DAY)
        self.assertEqual((result.daytime, result.lanes, result.threads, result.closes), (True, 2, 8, DAY.replace(hour=22)))
        self.assertEqual(pick_scan.strength_text(result), "낮 세기 · 갈래 2 × 8스레드")
        self.assertEqual(pick_scan.summary_text(picked, result), "고른 계정 3개 · 어림 3시간 · 13:00쯤 모두 끝")
        self.assertIn("22:00 이 되면 멈춰", pick_scan.mode_text(result))

    def test_before_the_status_is_read_it_does_not_make_up_a_time(self):
        picked = pick_scan.choices(None, self.config, DAY)[:1]
        result = pick_scan.estimate(picked, self.config.settings, DAY)
        self.assertEqual(pick_scan.summary_text(picked, result), "고른 계정 1개 · 얼마나 걸릴지는 재 봐야 압니다")

    def test_what_the_night_will_have_to_continue(self):
        picked = self.chosen("fresh", "bk")
        late = DAY.replace(hour=20)
        result = pick_scan.estimate(picked, self.config.settings, late)
        self.assertEqual(pick_scan.summary_text(picked, result),
                         "고른 계정 2개 · 22:00 까지 1개 끝, 나머지는 다음 스캔이 이어서: bk")

    def test_at_night_it_says_the_rest_follow(self):
        result = pick_scan.estimate(self.chosen("old", now=NIGHT), self.config.settings, NIGHT)
        self.assertEqual((result.mode, result.lanes, result.threads), ("night", 7, 16))
        self.assertIn("나머지 계정도 06:00 까지", pick_scan.mode_text(result).replace("12/23 ", ""))

    def test_the_line_after_it_ends(self):
        def item(status):
            return SimpleNamespace(baseline_status=status)

        summary = SimpleNamespace(accounts=[item("done"), item("done"), item("interrupted"), item("error")])
        self.assertEqual(pick_scan.finished_text(summary), "고른 스캔이 끝났습니다 - 2개 끝냄 · 1개는 다음에 이어서 · 1개 못 끝냄")


try:
    importlib.import_module("smvwp.qt.QtCore")
    HAVE_QT = True
except Exception:  # pragma: no cover - Qt 없는 곳에서는 화면 시험만 건너뛴다
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class DialogTests(_Choices):
    def dialog(self, preselected="", **kwargs):
        from tests.test_gui_smoke import _app
        from smvwp.gui.pick_scan_dialog import PickScanDialog

        _app()
        made = PickScanDialog(self.choices(), self.config.settings, preselected, now=DAY, **kwargs)
        self.addCleanup(made.deleteLater)
        return made

    def click(self, dialog, name):
        from smvwp.gui import pick_scan_dialog as module

        table = dialog.table
        row = next(row for row in range(table.rowCount()) if table.item(row, module.C_ACCOUNT).text() == name)
        table.cellClicked.emit(row, module.C_ACCOUNT)
        return table.item(row, module.C_PICK).text()

    def test_the_account_on_screen_is_already_picked(self):
        dialog = self.dialog("half")
        self.assertEqual(dialog.picked(), ["half"])
        self.assertTrue(dialog.run_btn.isEnabled())
        self.assertIn("고른 계정 1개", dialog.summary.text())

    def test_clicking_rows_numbers_them_in_order(self):
        dialog = self.dialog()
        self.assertFalse(dialog.run_btn.isEnabled())
        self.assertIn("누른 차례대로", dialog.summary.text())
        self.assertEqual([self.click(dialog, "fresh"), self.click(dialog, "old"), self.click(dialog, "half")],
                         ["1", "2", "3"])
        self.assertEqual(self.click(dialog, "fresh"), "", "다시 누르면 뺀다")
        self.assertEqual(dialog.picked(), ["old", "half"])

    def test_an_account_that_cannot_be_measured_is_not_picked(self):
        dialog = self.dialog("nowhere")
        self.assertEqual(dialog.picked(), [])
        self.click(dialog, "nowhere")
        self.assertEqual(dialog.picked(), [])

    def test_quick_picks(self):
        dialog = self.dialog()
        dialog.quick_buttons["oldest"].click()
        self.assertEqual(dialog.picked(), ["old", "half", "gone"])
        dialog.quick_buttons["unfinished"].click()
        self.assertEqual(dialog.picked(), ["half"])
        dialog.quick_buttons["none"].click()
        self.assertEqual(dialog.picked(), [])

    def test_making_way_for_the_daytime_scan_is_said(self):
        self.assertTrue(self.dialog().way_note.isHidden())
        self.assertFalse(self.dialog(makes_way=True).way_note.isHidden())


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class WorkerTests(unittest.TestCase):
    def test_making_way_stops_the_daytime_scan_and_waits_for_its_lock(self):
        from smvwp.scheduler import NightlyScanWorker

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            worker = NightlyScanWorker(data_dir, lambda: "config")
            with patch("smvwp.scheduler.nightly_scan.run_nightly_scan") as run:
                worker._work(True, ("a",), False)
                self.assertEqual(run.call_args.kwargs, {"triggered_by": "gui", "bypass_window": True, "only": ("a",)})
                run_id = scan_lock.acquire_lock(data_dir, "daytime")
                worker._work(True, ("a",), True)
            self.assertGreater(run.call_args.kwargs["lock_wait_seconds"], 60)
            asked = scan_lock.read_stop_request(data_dir)
            self.assertEqual((asked["run_id"], asked["by"]), (run_id, "pick"))


    def test_the_progress_window_names_the_picked_accounts(self):
        from smvwp.gui import now_strip

        i18n.set_language("ko")
        info = {"picked": ["pb", "pa"], "volumes": 1, "workers": 2}
        now = SimpleNamespace(info=info, triggered_by="gui", daytime=True, host="eda01")
        chips = now_strip.strength_chips(now)
        self.assertEqual([chips[0][0], chips[1][0], chips[1][2]], ["창에서 연 스캔", "고른 계정 2개", "pb, pa"])
        info["picked"] = []
        self.assertNotIn("고른 계정", " ".join(text for text, _kind, _tip in now_strip.strength_chips(now)))


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class ButtonTests(unittest.TestCase):
    """상세 스캔의 단추가 고르는 창을 열고, 고른 것만 돌린다."""

    def setUp(self):
        from tests.test_gui_smoke import _app
        from smvwp.gui.scan_tab import ScanTab

        _app()
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        for name in ("a", "b"):
            (Path(tmp.name) / name).mkdir()
            config_module.add_account(self.config, name, str(Path(tmp.name) / name), data_dir=self.data_dir)
        self.tab = ScanTab(self.data_dir, lambda: self.config)
        self.addCleanup(self.tab.deleteLater)
        self.said = []
        self.tab.status_message.connect(self.said.append)

    def press(self, answer):
        """단추를 누르고 창에서 `answer` 를 고른다 (None 이면 그만둔다). 부른 인자들."""

        from smvwp.qt.QtWidgets import QDialog
        from smvwp.gui import pick_scan_dialog

        seen = {}

        def execute(dialog):
            seen["makes_way"] = not dialog.way_note.isHidden()
            if answer is None:
                return QDialog.Rejected
            dialog.set_picked(answer)
            return QDialog.Accepted

        with patch.object(pick_scan_dialog.PickScanDialog, "exec", execute), \
                patch.object(self.tab._scan_worker, "run_async", return_value=True) as run, \
                patch.object(self.tab, "refresh"), patch.object(self.tab, "_check_cron_async"):
            self.tab._trigger_scan_now()
        return run.call_args, seen

    def test_only_what_was_picked_is_scanned(self):
        chosen = [self.config.accounts[1].account_id]
        call, seen = self.press(chosen)
        self.assertEqual(call.kwargs, {"bypass_window": True, "only": chosen, "make_way": False})
        self.assertFalse(seen["makes_way"])
        self.assertIn("고른 계정 1개를 재기 시작", self.said[-1])

    def test_closing_the_dialog_scans_nothing(self):
        self.assertIsNone(self.press(None)[0])

    def test_a_running_daytime_scan_makes_way(self):
        self.tab._running, self.tab._running_kind = True, "daytime"
        call, seen = self.press([self.config.accounts[0].account_id])
        self.assertTrue(call.kwargs["make_way"])
        self.assertTrue(seen["makes_way"])

    def test_a_running_night_scan_does_not(self):
        self.tab._running, self.tab._running_kind = True, "cron"
        self.assertIsNone(self.press([self.config.accounts[0].account_id])[0])

    def test_the_button_stays_usable_during_a_daytime_scan_only(self):
        for kind, usable in (("daytime", True), ("cron", False), ("terminal", False)):
            with self.subTest(kind=kind):
                snapshot = SimpleNamespace(
                    is_running=True, accounts=[], window_description="", pass_started_at=None, night=None, history=None,
                    live=None, recent=None, latest_run={
                        "run_id": "r", "status": "running", "triggered_by": kind, "started_at": "2026-12-22T01:00:00+00:00",
                        "ended_at": None, "current_path": None, "current_account_id": None})
                self.tab._on_scan_status_ready(snapshot)
                self.assertEqual(self.tab.status_card.run_btn.isEnabled(), usable)

    def test_after_a_picked_run_the_line_says_what_came_of_it(self):
        summary = nightly_scan.RunSummary(started=True, status="completed", picked=1, accounts=[
            nightly_scan.AccountOutcome("a", "a", "done", 1)])
        with patch.object(self.tab, "refresh"):
            self.tab._on_scan_finished(summary)
        self.assertEqual(self.said[-1], "고른 스캔이 끝났습니다 - 1개 끝냄")


if __name__ == "__main__":
    unittest.main()
