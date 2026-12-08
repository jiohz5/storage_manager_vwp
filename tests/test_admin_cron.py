"""관리자만 바꾼다 (`smvwp.admin_user`) + cron 걸기 전에 보이고 묻기 (`smvwp.cron_setup`).

2026-12-08 사용자 결정 - 관리자 VWP id 는 jioh, 그 밖의 누구도 cron 이나 파일을 바꾸지 않는다.
`setup_cron.csh` 는 지금 crontab · 돌고 있는 것 · 바꿀 것 · 돌고 있는 것을 어떻게 하는지를
보인 다음 묻는다.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import smvwp  # noqa: E402
import smvwp_cli  # noqa: E402
from smvwp import admin_user, config as config_module, cron_setup, cron_status, scan_lock  # noqa: E402
from smvwp import scan_plan, usage_log  # noqa: E402
from tests.test_read_only_scope import _Folder  # noqa: E402

# conftest 가 바꿔 끼우기 전의 것 (모듈을 읽을 때 잡아 둔다).
ORIGINAL_CURRENT_USER = admin_user.current_user


def as_user(name):
    return patch.object(admin_user, "current_user", lambda: name)


def proc(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class AdminUserTests(_Folder):
    def test_the_default_admin_is_jioh(self):
        self.assertEqual(config_module.Settings().admin_users, "jioh")
        self.assertEqual(admin_user.admins_of(config_module.Settings()), ["jioh"])
        self.assertIn('"admin_users": "jioh"', self.config_text())

    def test_names_split_on_commas_and_spaces_once_each(self):
        self.assertEqual(admin_user.parse("jioh, kim  lee,JIOH"), ["jioh", "kim", "lee"])
        self.assertEqual(admin_user.parse(["jioh", "kim"]), ["jioh", "kim"])
        self.assertEqual(admin_user.parse(""), [])

    def test_an_empty_setting_falls_back_to_the_default_not_to_everyone(self):
        settings = config_module.Settings(admin_users=" , ")
        self.assertEqual(admin_user.admins_of(settings), ["jioh"])

    def test_the_admins_are_read_without_writing(self):
        raw = json.loads(self.config_text())
        raw["settings"]["admin_users"] = "kim, jioh"
        config_module.config_file(self.data_dir).write_text(json.dumps(raw), encoding="utf-8")
        before = config_module.config_file(self.data_dir).stat().st_mtime_ns
        self.assertEqual(admin_user.admins_in(self.data_dir), ["kim", "jioh"])
        self.assertEqual(config_module.config_file(self.data_dir).stat().st_mtime_ns, before)

    def test_no_or_broken_settings_mean_the_default(self):
        self.assertEqual(admin_user.admins_in(self.root / "nowhere"), ["jioh"])
        config_module.config_file(self.data_dir).write_text("{broken", encoding="utf-8")
        self.assertEqual(admin_user.admins_in(self.data_dir), ["jioh"])

    def test_names_compare_without_case_and_an_unknown_user_is_not_admin(self):
        self.assertTrue(admin_user.is_admin(["jioh"], "JIOH"))
        self.assertFalse(admin_user.is_admin(["jioh"], "kim"))
        self.assertFalse(admin_user.is_admin(["jioh"], ""))

    @unittest.skipIf(os.name == "nt", "pwd 는 POSIX 에만")
    def test_the_login_account_wins_over_the_user_variable(self):
        """`setenv USER jioh` 한 줄로 관리자가 되면 안 된다."""

        import pwd

        with patch.dict(os.environ, {"USER": "jioh", "LOGNAME": "jioh"}):
            self.assertEqual(ORIGINAL_CURRENT_USER(), pwd.getpwuid(os.geteuid()).pw_name)


class CliGateTests(_Folder):
    def setUp(self):
        super().setUp()
        self.err = io.StringIO()

    def main(self, *argv, user="kim"):
        with as_user(user), contextlib.redirect_stderr(self.err), \
                contextlib.redirect_stdout(io.StringIO()):
            return smvwp_cli.main([*argv, "--data-dir", str(self.data_dir)])

    def test_someone_else_cannot_collect(self):
        with patch("smvwp.cycle.run_collection_cycle") as cycle:
            self.assertEqual(self.main("collect"), smvwp_cli.NOT_ADMIN_EXIT)
        cycle.assert_not_called()
        self.assertIn("관리자(jioh)만 수집을 돌릴 수 있습니다", self.err.getvalue())
        self.assertIn("kim", self.err.getvalue())

    def test_someone_else_cannot_scan_or_stop_a_scan(self):
        with patch("smvwp.nightly_scan.run_nightly_scan") as run, \
                patch("smvwp.nightly_scan.request_stop") as stop:
            self.assertEqual(self.main("scan", "--now"), smvwp_cli.NOT_ADMIN_EXIT)
            self.assertEqual(self.main("scan", "--stop"), smvwp_cli.NOT_ADMIN_EXIT)
        run.assert_not_called()
        stop.assert_not_called()

    def test_someone_else_cannot_prepare_or_install_cron(self):
        with patch("smvwp.cron_setup.write_crontab") as write:
            self.assertEqual(self.main("prepare"), smvwp_cli.NOT_ADMIN_EXIT)
            self.assertEqual(self.main("cron", "--yes"), smvwp_cli.NOT_ADMIN_EXIT)
        write.assert_not_called()

    def test_looking_is_for_everyone_and_writes_nothing(self):
        with patch.object(smvwp_cli, "_print_scan_status", return_value=0) as status:
            self.assertEqual(self.main("scan", "--status"), 0)
        status.assert_called_once()
        self.assertTrue(config_module.is_read_only())
        self.assertFalse(usage_log.record(self.data_dir, usage_log.ACCOUNTS_OPENED))

    def test_the_admin_passes(self):
        args = smvwp_cli.build_parser().parse_args(["collect", "--data-dir", str(self.data_dir)])
        self.assertIsNone(smvwp_cli.admin_gate(args))
        self.assertFalse(config_module.is_read_only())

    def test_another_admin_from_the_settings_passes(self):
        self.config.settings.admin_users = "jioh, kim"
        config_module.save_config(self.data_dir, self.config)
        args = smvwp_cli.build_parser().parse_args(["collect", "--data-dir", str(self.data_dir)])
        with as_user("kim"):
            self.assertIsNone(smvwp_cli.admin_gate(args))


class GuiStartAdminTests(_Folder):
    def start(self, user, *argv):
        args = smvwp_cli.build_parser().parse_args(["gui", *argv])
        out = io.StringIO()
        with as_user(user), contextlib.redirect_stdout(out):
            start = smvwp_cli.gui_start(args, self.data_dir, home=self.home)
        return start, out.getvalue()

    def test_someone_else_gets_a_view_only_window_even_on_a_writable_folder(self):
        start, said = self.start("kim")
        self.assertTrue(start.writable)
        self.assertFalse(start.admin)
        self.assertTrue(start.view_only)
        self.assertTrue(config_module.is_read_only())
        self.assertIn("관리자(jioh)가 아닌 계정(kim)", said)

    def test_someone_elses_window_logs_go_home_not_into_the_data_folder(self):
        start, _said = self.start("kim")
        self.assertNotEqual(start.log_dir, self.data_dir)
        self.assertEqual(start.log_dir, smvwp_cli.paths.pointer_dir(self.home))

    def test_the_admin_window_can_change_things(self):
        start, said = self.start("jioh")
        self.assertTrue(start.admin)
        self.assertFalse(start.view_only)
        self.assertEqual(start.log_dir, self.data_dir)
        self.assertNotIn("관리자", said)


class ViewOnlyCronChipTests(unittest.TestCase):
    """보기 전용 창은 자기 계정의 빈 crontab 을 읽어 '수집 없음 · 밤 없음' 을 경고색으로 띄웠다."""

    def test_the_admins_cron_is_one_quiet_chip(self):
        status = cron_status.for_admin("jioh")
        self.assertEqual(cron_status.summary_key(status), "cron.admin")
        chips = scan_plan.cron_chips(status, config_module.Settings())
        self.assertEqual([chip[0] for chip in chips], ["admin"])
        self.assertEqual(chips[0][2], "soft")
        self.assertIn("jioh", chips[0][1])
        self.assertIn("jioh", scan_plan.crontab_text(status))

    def test_the_week_is_drawn_as_if_the_nights_run(self):
        self.assertTrue(scan_plan.nights_run(cron_status.for_admin("jioh"), config_module.Settings()))


class ViewOnlyWindowCronTests(_Folder):
    def test_a_view_only_window_shows_the_admins_cron_not_its_own(self):
        from tests.test_gui_smoke import _BACKGROUND, _app, _top_level_addresses, drop_new_windows

        _app()
        self.addCleanup(drop_new_windows, _top_level_addresses())
        for target in _BACKGROUND:
            patcher = patch(target, lambda *args, **kwargs: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        from smvwp.gui.main_window import MainWindow

        window = MainWindow(self.data_dir, self.config, view_only=True)
        self.addCleanup(window.close)
        tab = window._scan_tab
        with patch.object(cron_status, "read_status") as read:
            tab._load_cron_status()
        read.assert_not_called()
        self.assertEqual(tab._cron_status.owner, "jioh")
        # 읽는 사이 이 계정의 것이 들어와도 그리는 것은 관리자의 것.
        tab._cron_status = cron_status.CronStatus(available=True)
        tab._render_cron_status()
        self.assertIn("jioh", tab.cron_status_label.text())
        self.assertEqual(tab.overview_page._cron.owner, "jioh")


# -- cron_setup -------------------------------------------------------------

PY, APP, DATA = "/py/bin/python3", "/home/jioh/smvwp", "/nfs/data"
NICE = "nice -n 10 ionice -c2 -n7 "


def lines(**kwargs):
    return cron_setup.desired_lines(kwargs.pop("python", PY), kwargs.pop("app", APP), DATA,
                                    prefix=NICE, **kwargs)


def lock(version=smvwp.__version__, app_dir=APP, triggered_by="cron"):
    return scan_lock.LockInfo(run_id="r" * 32, pid=4242, triggered_by=triggered_by,
                              started_at="2026-12-07T13:00:00+00:00", host="vwp01",
                              version=version, app_dir=app_dir)


class DesiredLineTests(unittest.TestCase):
    def test_the_lines_are_what_the_old_csh_wrote(self):
        """같은 자리에 다시 걸면 '그대로' 로 나와야 한다 - 글자까지 같게."""

        got = lines()
        self.assertEqual(got["collector"], (
            "*/15 * * * * /py/bin/python3 /home/jioh/smvwp/smvwp_cli.py collect --data-dir /nfs/data "
            ">> /nfs/data/logs/collector_cron.log 2>&1 # storage_manager_vwp_v2_collector"))
        self.assertEqual(got["nightly"], (
            "0 22 * * * nice -n 10 ionice -c2 -n7 /py/bin/python3 /home/jioh/smvwp/smvwp_cli.py scan "
            "--data-dir /nfs/data >> /nfs/data/logs/nightly_scan_cron.log 2>&1 "
            "# storage_manager_vwp_v2_nightly_scan"))
        self.assertEqual(got["daytime"], (
            "15 6-21 * * * nice -n 10 ionice -c2 -n7 /py/bin/python3 /home/jioh/smvwp/smvwp_cli.py scan "
            "--daytime --data-dir /nfs/data >> /nfs/data/logs/daytime_scan_cron.log 2>&1 "
            "# storage_manager_vwp_v2_daytime_scan"))

    def test_collector_only_drops_the_scan_lines(self):
        got = lines(collector_only=True)
        self.assertTrue(got["collector"])
        self.assertEqual((got["nightly"], got["daytime"]), ("", ""))

    def test_nice_is_added_only_when_the_machine_has_it(self):
        self.assertEqual(cron_setup.nice_prefix(lambda name: None), "")
        self.assertEqual(cron_setup.nice_prefix(lambda name: "/bin/" + name), NICE)

    def test_the_markers_are_the_ones_the_window_looks_for(self):
        for key, marker in cron_status.ENTRY_MARKERS:
            self.assertTrue(lines()[key].endswith(marker))


class CrontabTests(unittest.TestCase):
    def test_no_crontab_yet_is_empty_not_an_error(self):
        got = cron_setup.read_crontab(lambda *a, **k: proc("", 1, "no crontab for jioh"))
        self.assertTrue(got.ok)
        self.assertEqual(got.lines, [])

    def test_any_other_failure_means_we_do_not_know(self):
        got = cron_setup.read_crontab(lambda *a, **k: proc("", 1, "permission denied"))
        self.assertFalse(got.ok)
        self.assertIn("permission", got.error)

    def test_other_peoples_lines_stay_and_ours_are_replaced(self):
        current = cron_setup.Crontab(lines=[
            "MAILTO=\"\"",
            "0 1 * * * /usr/bin/backup.sh",
            "#" + lines(app="/old")["nightly"],
            lines(app="/old")["collector"],
        ])
        text = cron_setup.new_crontab(current, lines())
        self.assertEqual(text.splitlines(), [
            "MAILTO=\"\"", "0 1 * * * /usr/bin/backup.sh",
            lines()["collector"], lines()["nightly"], lines()["daytime"]])
        self.assertEqual(cron_setup.new_crontab(current, {k: "" for k in cron_setup.KEYS}).splitlines(),
                         ["MAILTO=\"\"", "0 1 * * * /usr/bin/backup.sh"])


class PlanTests(unittest.TestCase):
    def plan(self, current, desired=None, action="install", **kwargs):
        crontab = cron_setup.Crontab(lines=current)
        return cron_setup.make_plan(action, crontab, lines() if desired is None else desired,
                                    kwargs.pop("processes", []), version=smvwp.__version__,
                                    app_dir=APP, **kwargs)

    def kinds(self, plan):
        return {change.key: change.kind for change in plan.changes}

    def test_the_same_lines_again_change_nothing(self):
        plan = self.plan(list(lines().values()))
        self.assertEqual(set(self.kinds(plan).values()), {cron_setup.SAME})
        self.assertFalse(plan.has_work)

    def test_a_new_folder_changes_and_a_missing_line_is_added(self):
        old = lines(app="/old/smvwp")
        plan = self.plan([old["collector"], old["nightly"]])
        self.assertEqual(self.kinds(plan), {"collector": cron_setup.CHANGE, "nightly": cron_setup.CHANGE,
                                            "daytime": cron_setup.ADD})
        self.assertTrue(plan.has_work)

    def test_collector_only_removes_the_scan_lines(self):
        plan = self.plan(list(lines().values()), lines(collector_only=True))
        self.assertEqual(self.kinds(plan), {"collector": cron_setup.SAME, "nightly": cron_setup.REMOVE,
                                            "daytime": cron_setup.REMOVE})

    def test_an_old_scan_is_asked_to_stop_and_a_current_one_is_left(self):
        self.assertTrue(self.plan([], lock_info=lock(version="")).stop_scan)
        self.assertTrue(self.plan([], lock_info=lock(version="2000.01.01.1")).stop_scan)
        self.assertTrue(self.plan([], lock_info=lock(app_dir="/old/smvwp")).stop_scan)
        self.assertTrue(self.plan([], lock_info=lock(version="", triggered_by="gui")).stop_scan)
        # 사람이 창 · 터미널에서 연 이 판의 스캔은 그대로 - cron 이 띄운 것이 아니다.
        self.assertFalse(self.plan([], lock_info=lock(triggered_by="gui")).stop_scan)
        self.assertFalse(self.plan([], lock_info=lock(triggered_by="terminal")).stop_scan)

    def test_a_scan_cron_started_is_asked_to_stop_when_new_lines_go_on(self):
        """2026-12-09 - setup_cron 은 걸려 있던 cron 작업에 안전 중지를 걸고 새 줄을 얹는다."""

        old = lines(app="/old/smvwp")
        for trigger in ("cron", "daytime"):
            plan = self.plan(list(old.values()), lock_info=lock(triggered_by=trigger))
            self.assertTrue(plan.changes_crontab)
            self.assertTrue(plan.stop_scan, trigger)
            self.assertTrue(plan.scan_from_cron)

    def test_nothing_changing_leaves_a_current_cron_scan_alone(self):
        """줄이 그대로면 새로 얹을 것이 없다 - 보러 왔다가 밤 스캔을 멈추게 하면 안 된다."""

        plan = self.plan(list(lines().values()), lock_info=lock())
        self.assertFalse(plan.changes_crontab)
        self.assertFalse(plan.stop_scan)
        self.assertFalse(plan.has_work)

    def test_keep_running_and_not_admin_never_stop(self):
        self.assertFalse(self.plan([], lock_info=lock(version=""), keep_running=True).stop_scan)
        self.assertFalse(self.plan([], lock_info=lock(version=""), can_stop=False).stop_scan)

    def test_taking_cron_down_stops_even_a_current_scan(self):
        """내리는 것은 업데이트 앞 - 파일을 갈아끼우는 동안 돌고 있으면 반쯤 쓰인 코드를 읽는다."""

        plan = self.plan(list(lines().values()), action="remove", lock_info=lock())
        self.assertTrue(plan.stop_scan)
        self.assertEqual(set(self.kinds(plan).values()), {cron_setup.REMOVE})


class ProcessTests(unittest.TestCase):
    PS = (
        "  101 jioh        40 /py/bin/python3 /home/jioh/smvwp/smvwp_cli.py collect --data-dir /nfs/data\n"
        "  202 jioh      7800 nice -n 10 /py/bin/python3 /old/smvwp/smvwp_cli.py scan --data-dir /nfs/data\n"
        "  303 jioh         1 /py/bin/python3 /home/jioh/smvwp/smvwp_cli.py cron --show\n"
        "  404 kim         10 vim smvwp_cli.py\n"
        "  505 jioh         2 /py/bin/python3 /home/jioh/smvwp/smvwp_cli.py scan --status\n"
    )

    def test_ps_lines_become_our_runs_but_not_ourselves(self):
        found = cron_setup.running_processes(lambda *a, **k: proc(self.PS), own_pid=505)
        self.assertEqual([(p.pid, p.what) for p in found], [(101, "collect"), (202, "scan")])
        self.assertEqual(found[1].app_dir, "/old/smvwp")

    def test_no_ps_is_an_empty_list(self):
        def missing(*a, **k):
            raise FileNotFoundError("ps")

        self.assertEqual(cron_setup.running_processes(missing), [])

    def test_old_code_is_another_folder_or_started_before_the_files(self):
        now = 1_000_000.0
        collect = cron_setup.Process(101, "jioh", 40, f"{PY} {APP}/smvwp_cli.py collect")
        self.assertEqual(cron_setup.process_is_old(collect, APP, now - 3600, now), "")
        self.assertIn("옛 코드", cron_setup.process_is_old(collect, APP, now - 10, now))
        other = cron_setup.Process(202, "jioh", 5, f"{PY} /old/smvwp/smvwp_cli.py scan")
        self.assertIn("/old/smvwp", cron_setup.process_is_old(other, APP, None, now))


class RenderTests(unittest.TestCase):
    def test_the_four_parts_say_what_is_there_what_runs_what_changes_and_what_stops(self):
        old = lines(app="/old/smvwp")
        crontab = cron_setup.Crontab(lines=["0 1 * * * /usr/bin/backup.sh", old["collector"]])
        procs = [cron_setup.Process(101, "jioh", 40, f"{PY} {APP}/smvwp_cli.py collect")]
        plan = cron_setup.make_plan("install", crontab, lines(), procs, lock_info=lock(version=""),
                                    version=smvwp.__version__, app_dir=APP)
        text = "\n".join(cron_setup.render(plan, ["== cron 걸기 =="], scan_age=4800,
                                           scan_started="2026-12-07 22:00"))
        for part in ("[1] 지금", "[2] 지금 돌고 있는 것", "[3] 바꿀 것", "[4] 돌고 있는 것은"):
            self.assertIn(part, text)
        self.assertIn("다른 줄 1개 - 건드리지 않습니다", text)
        self.assertIn("지금: */15 * * * * /py/bin/python3 /old/smvwp/smvwp_cli.py collect", text)
        self.assertIn("새로: */15 * * * * /py/bin/python3 /home/jioh/smvwp/smvwp_cli.py collect", text)
        self.assertIn("바뀌는 곳: /old/smvwp/smvwp_cli.py -> /home/jioh/smvwp/smvwp_cli.py", text)
        self.assertIn("새로 등록", text)
        self.assertIn("PID 4242", text)
        self.assertIn("옛 판", text)
        self.assertIn("1시간 20분째", text)
        self.assertIn("안전 중지 요청", text)
        self.assertIn("kill 하지 않음", text)
        self.assertIn("수집", text)
        self.assertNotIn("storage_manager_vwp_v2_", text)

    def test_show_stops_after_what_runs(self):
        plan = cron_setup.make_plan("show", cron_setup.Crontab(), {}, [], version="x", app_dir=APP)
        text = "\n".join(cron_setup.render(plan, []))
        self.assertIn("돌고 있는 수집 · 상세 스캔이 없습니다", text)
        self.assertNotIn("[3]", text)


class CronCommandTests(_Folder):
    def setUp(self):
        super().setUp()
        self.written = []
        self.current = cron_setup.Crontab(lines=["0 1 * * * /usr/bin/backup.sh"])
        for target, value in (
                ("smvwp.cron_setup.read_crontab", lambda *a, **k: self.current),
                ("smvwp.cron_setup.running_processes", lambda *a, **k: []),
                ("smvwp.cron_setup.write_crontab", lambda text, *a, **k: self.written.append(text)),
                ("smvwp.cron_setup.nice_prefix", lambda *a, **k: "")):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_cron(self, *argv, user="jioh", tty=False):
        out = io.StringIO()
        with as_user(user), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                patch.object(sys.stdin, "isatty", lambda: tty, create=True):
            code = smvwp_cli.main(["cron", *argv, "--data-dir", str(self.data_dir)])
        return code, out.getvalue()

    def test_yes_writes_the_three_lines_after_the_others(self):
        code, said = self.run_cron("--yes")
        self.assertEqual(code, 0, said)
        self.assertEqual(len(self.written), 1)
        written = self.written[0].splitlines()
        self.assertEqual(written[0], "0 1 * * * /usr/bin/backup.sh")
        self.assertEqual(len(written), 4)
        self.assertIn("[3] 바꿀 것", said)
        self.assertIn("== 끝 ==", said)
        self.assertTrue((self.data_dir / "logs").is_dir())

    def test_it_never_asks_yes_or_no(self):
        """2026-12-09 - 묻지 않고 바로 건다 (터미널이든 아니든, --yes 가 없어도)."""

        for tty in (True, False):
            self.written.clear()
            with patch("builtins.input", side_effect=AssertionError("묻지 않아야 함")):
                code, said = self.run_cron(tty=tty)
            self.assertEqual(code, 0, said)
            self.assertEqual(len(self.written), 1)
            self.assertNotIn("[y/N]", said)
            self.assertIn("== 끝 ==", said)

    def test_a_cron_scan_of_this_version_is_asked_to_stop_and_new_lines_go_on(self):
        patcher = patch.object(scan_lock, "_pid_alive", lambda pid: True)
        patcher.start()
        self.addCleanup(patcher.stop)
        scan_lock.lock_file(self.data_dir).write_text(json.dumps({
            "run_id": "c" * 32, "pid": os.getpid(), "triggered_by": "cron",
            "started_at": "2026-12-07T13:00:00+00:00", "host": scan_lock.this_host(),
            "version": smvwp.__version__, "app_dir": str(ROOT)}), encoding="utf-8")
        with patch("builtins.input", side_effect=AssertionError("묻지 않아야 함")):
            code, said = self.run_cron(tty=True)
        self.assertEqual(code, 0, said)
        self.assertEqual(len(self.written), 1)
        self.assertTrue(scan_lock.is_stop_requested(self.data_dir, "c" * 32))
        self.assertIn("cron 이 띄운 것", said)
        self.assertIn("안전 중지를 요청했습니다", said)

    def test_nothing_to_do_does_not_ask(self):
        self.current = cron_setup.Crontab(lines=list(cron_setup.desired_lines(
            os.environ.get("STORAGE_MANAGER_PYTHON_BIN") or sys.executable,
            str(ROOT), str(self.data_dir.resolve()), prefix="").values()))
        with patch("builtins.input", side_effect=AssertionError("묻지 않아야 함")):
            code, said = self.run_cron(tty=True)
        self.assertEqual(code, 0, said)
        self.assertIn("바꿀 것이 없습니다", said)
        self.assertEqual(self.written, [])

    def test_an_unreadable_crontab_is_never_overwritten(self):
        self.current = cron_setup.Crontab(ok=False, error="permission denied")
        code, said = self.run_cron("--yes")
        self.assertEqual(code, 1)
        self.assertEqual(self.written, [])
        self.assertIn("남의 줄을 지우게 됩니다", said)

    def test_an_old_scan_gets_a_safe_stop_request(self):
        # 윈도에서 `os.kill(pid, 0)` 은 그 프로세스를 끝낸다 - 살아 있는지는 가짜로.
        patcher = patch.object(scan_lock, "_pid_alive", lambda pid: True)
        patcher.start()
        self.addCleanup(patcher.stop)
        scan_lock.lock_file(self.data_dir).write_text(json.dumps({
            "run_id": "a" * 32, "pid": os.getpid(), "triggered_by": "cron",
            "started_at": "2026-12-07T13:00:00+00:00", "host": scan_lock.this_host()}),
            encoding="utf-8")
        code, said = self.run_cron("--yes")
        self.assertEqual(code, 0, said)
        self.assertTrue(scan_lock.is_stop_requested(self.data_dir, "a" * 32))
        self.assertIn("안전 중지를 요청했습니다", said)

    def test_anyone_may_look(self):
        code, said = self.run_cron("--show", user="kim")
        self.assertEqual(code, 0, said)
        self.assertIn("관리자 아님", said)
        self.assertEqual(self.written, [])

    def test_a_new_scan_lock_says_its_version_and_folder(self):
        run_id = scan_lock.acquire_lock(self.data_dir, "terminal")
        self.addCleanup(scan_lock.release_lock, self.data_dir, run_id)
        info = scan_lock.read_lock(self.data_dir)
        self.assertEqual(info.version, smvwp.__version__)
        self.assertEqual(Path(info.app_dir), ROOT)


class SetupScriptTests(unittest.TestCase):
    def test_the_script_hands_over_to_the_cli_and_can_still_remove_without_python(self):
        script = (ROOT / "setup_cron.csh").read_text(encoding="utf-8")
        self.assertIn('smvwp_cli.py" cron', script)
        self.assertIn("$argv:q", script)
        self.assertIn('"$argv[1]" == "--remove"', script)
        for _key, marker in cron_status.ENTRY_MARKERS:
            self.assertIn(marker, script)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
