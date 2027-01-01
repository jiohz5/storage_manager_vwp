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
        from tests.support import drop_new_windows, top_level_windows
        from tests.test_gui_smoke import _BACKGROUND, _app

        _app()
        self.addCleanup(drop_new_windows, top_level_windows())
        for target in _BACKGROUND:
            patcher = patch(target, lambda *args, **kwargs: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        from smvwp.gui.main_window import MainWindow

        window = MainWindow(self.data_dir, self.config, view_only=True)
        self.addCleanup(window.close)
        tab = window._scan_tab
        with patch.object(cron_status, "read_status") as read:
            tab._check_cron_async()
        read.assert_not_called()
        self.assertEqual(tab._cron_status.owner, "jioh")
        # 읽는 사이 이 계정의 것이 들어와도 그리는 것은 관리자의 것.
        tab._cron_status = cron_status.CronStatus(available=True)
        tab._render_cron_status()
        self.assertIn("jioh", tab.status_card.cron_label.text())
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

    def test_even_with_the_same_lines_a_cron_scan_is_stopped_to_restart(self):
        """2026-12-09 - setup_cron 한 번이면 멈추고 다시 띄운다, 선택권 없이 (예전: 줄이 그대로면
        cron 스캔을 그대로 뒀다 - 새 판을 풀어도 옛 코드로 밤새 돌았다)."""

        for trigger in ("cron", "daytime"):
            plan = self.plan(list(lines().values()), lock_info=lock(triggered_by=trigger))
            self.assertFalse(plan.changes_crontab)
            self.assertTrue(plan.stop_scan, trigger)
            self.assertTrue(plan.has_work)
        # 보기만은 그대로.
        self.assertFalse(self.plan(list(lines().values()), action="show", lock_info=lock()).stop_scan)

    def test_a_scan_an_earlier_setup_cron_stopped_and_never_restarted_is_resumed(self):
        """2026-12-09 실기 - 준비가 터져 다시 띄우기까지 못 갔다. 우리가 건 중지 요청이 남아 있고
        아무것도 안 돌면 이번에 다시 띄운다. 사람이 건 중지(`scan --stop`, 창)는 그대로 둔다."""

        ours = {"run_id": "e" * 32, "by": cron_setup.SETUP_CRON_BY}
        self.assertEqual(self.plan([], stopped_earlier=ours).resume_run, "e" * 32)
        self.assertTrue(self.plan(list(lines().values()), stopped_earlier=ours).has_work)
        self.assertEqual(self.plan([], stopped_earlier={"run_id": "e" * 32}).resume_run, "")
        self.assertEqual(self.plan([], stopped_earlier=ours, can_stop=False).resume_run, "")
        self.assertEqual(self.plan([], action="show", stopped_earlier=ours).resume_run, "")
        self.assertEqual(self.plan([], lock_info=lock(), stopped_earlier=ours).resume_run, "")

    def test_not_admin_never_stops_and_there_is_no_keep_running(self):
        self.assertFalse(self.plan([], lock_info=lock(version=""), can_stop=False).stop_scan)
        with self.assertRaises(TypeError):
            self.plan([], lock_info=lock(), keep_running=True)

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
        self.assertIn("새 판으로 다시 띄웁니다", text)
        self.assertIn("준비", text)
        self.assertNotIn("storage_manager_vwp_v2_", text)

    def test_show_stops_after_what_runs(self):
        plan = cron_setup.make_plan("show", cron_setup.Crontab(), {}, [], version="x", app_dir=APP)
        text = "\n".join(cron_setup.render(plan, []))
        self.assertIn("돌고 있는 수집 · 상세 스캔이 없습니다", text)
        self.assertNotIn("[3]", text)


class FakeProc:
    def __init__(self, pid=777, code=None):
        self.pid = pid
        self.code = code

    def poll(self):
        return self.code


def write_lock(data_dir, run_id, version=smvwp.__version__, triggered_by="cron", app_dir=str(ROOT),
               pid=None):
    scan_lock.lock_file(data_dir).write_text(json.dumps({
        "run_id": run_id, "pid": os.getpid() if pid is None else pid, "triggered_by": triggered_by,
        "started_at": "2026-12-09T13:00:00+00:00", "host": scan_lock.this_host(),
        "version": version, "app_dir": app_dir}), encoding="utf-8")
    return scan_lock.read_lock(data_dir)


class WaitAndRestartTests(unittest.TestCase):
    """2026-12-09 - 멈추기를 기다리고, 무엇으로 다시 띄울지 고르고, 새 세션으로 띄운다."""

    def setUp(self):
        import tempfile

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        # 윈도에서 `os.kill(pid, 0)` 은 그 프로세스를 끝낸다 - 살아 있는지는 가짜로 (pid 마다).
        self.alive = {}
        patcher = patch.object(scan_lock, "_pid_alive", lambda pid: self.alive.get(pid, False))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.t = 0.0
        self.told = []

    def held(self, run_id, pid, **kwargs):
        self.alive[pid] = True
        return write_lock(self.data_dir, run_id, pid=pid, **kwargs)

    def wait(self, holder, sleep, **kwargs):
        return cron_setup.wait_for_stop(self.data_dir, holder, smvwp.__version__, str(ROOT),
                                        tell=self.told.append, sleep=sleep, clock=self.clock, **kwargs)

    def clock(self):
        return self.t

    def test_the_restart_command_is_the_cron_line_with_a_lock_wait(self):
        for key in cron_setup.KEYS:
            self.assertEqual(lines()[key], f"{cron_setup.SCHEDULES[key]} "
                             f"{cron_setup.job_command(key, PY, APP, DATA, NICE)} {cron_setup.MARKERS[key]}")
        command = cron_setup.job_command("nightly", PY, APP, DATA, NICE, wait_lock=600)
        self.assertEqual(command, f"{NICE}{PY} {APP}/smvwp_cli.py scan --wait-lock 600 --data-dir {DATA} "
                                  f">> {DATA}/logs/nightly_scan_cron.log 2>&1")
        self.assertIn("scan --daytime --wait-lock 7200 ",
                      cron_setup.job_command("daytime", PY, APP, DATA, wait_lock=7200))

    def test_what_comes_back_is_the_line_for_this_hour(self):
        self.assertEqual(cron_setup.restart_key(lines(), night=True, daytime_on=False), "nightly")
        self.assertEqual(cron_setup.restart_key(lines(), night=False, daytime_on=True), "daytime")
        self.assertEqual(cron_setup.restart_key(lines(), night=False, daytime_on=False), "")
        self.assertEqual(cron_setup.restart_key(lines(collector_only=True), night=True, daytime_on=True), "")
        from datetime import datetime

        settings = config_module.Settings()
        self.assertTrue(cron_setup.in_night_window(settings, datetime(2026, 12, 9, 23, 0)))
        self.assertFalse(cron_setup.in_night_window(settings, datetime(2026, 12, 9, 12, 0)))

    def test_it_waits_until_the_lock_is_let_go_and_says_how_long(self):
        holder = self.held("a" * 32, 101)

        def sleep(seconds):
            self.t += seconds
            if self.t >= 40:
                scan_lock.lock_file(self.data_dir).unlink(missing_ok=True)
                self.alive[101] = False

        self.assertEqual(self.wait(holder, sleep), cron_setup.FREE)
        self.assertTrue(any("멈추기를 기다리는 중 - 30초째" in line for line in self.told), self.told)

    def test_it_also_waits_for_the_wrap_up_after_the_lock_is_let_go(self):
        """2026-12-09 실기 `[SM E-J8MG2-DXHK6-01J2N-OE]` - 스캔은 잠금을 놓은 뒤 요약 · 헬스체크 ·
        보고서를 쓴다. 잠금만 보고 준비를 시작해 그 쓰기와 부딪쳤다 ("database is locked")."""

        holder = self.held("a" * 32, 101)

        def sleep(seconds):
            self.t += seconds
            if self.t >= 10:
                scan_lock.lock_file(self.data_dir).unlink(missing_ok=True)   # 잠금은 놓고
            if self.t >= 60:
                self.alive[101] = False                                      # 마무리 끝

        self.assertEqual(self.wait(holder, sleep), cron_setup.FREE)
        self.assertGreaterEqual(self.t, 60)
        self.assertEqual(sum("마무리(요약 · 헬스체크 · 보고서)" in line for line in self.told), 1, self.told)

        # 창에서 돈 스캔은 창이 떠 있는 한 프로세스가 살아 있다 - 기다리지 않는다.
        self.t, gui = 0.0, self.held("g" * 32, 202, triggered_by="gui", version="")
        scan_lock.lock_file(self.data_dir).unlink()
        self.assertEqual(self.wait(gui, lambda s: None), cron_setup.FREE)

    def test_an_old_waiter_that_grabs_the_lock_is_stopped_too_and_a_new_one_is_left(self):
        holder = self.held("a" * 32, 101)
        steps = iter([lambda: self.held("b" * 32, 102, version=""),
                      lambda: self.held("c" * 32, 103, triggered_by="daytime")])

        def sleep(seconds):
            self.t += seconds
            next(steps)()

        self.assertEqual(self.wait(holder, sleep), cron_setup.TAKEN)
        self.assertTrue(scan_lock.is_stop_requested(self.data_dir, "b" * 32))
        self.assertEqual(scan_lock.read_stop_request(self.data_dir)["by"], cron_setup.SETUP_CRON_BY)
        self.assertTrue(any("옛 판 스캔이 이어 잠금을 쥐었습니다" in line for line in self.told))

    def test_it_gives_up_after_the_limit_or_on_ctrl_c(self):
        holder = self.held("a" * 32, 101)

        def sleep(seconds):
            self.t += seconds

        self.assertEqual(self.wait(holder, sleep, timeout=20), cron_setup.TIMEOUT)

        def ctrl_c(seconds):
            raise KeyboardInterrupt

        self.assertEqual(self.wait(holder, ctrl_c), cron_setup.INTERRUPTED)

    def test_it_is_launched_like_cron_in_its_own_session(self):
        seen = {}

        def popen(argv, **kwargs):
            seen.update(argv=argv, **kwargs)
            return FakeProc()

        self.assertEqual(cron_setup.launch("echo hi >> /x/log 2>&1", popen=popen).pid, 777)
        self.assertEqual(seen["argv"], ["/bin/sh", "-c", "echo hi >> /x/log 2>&1"])
        self.assertTrue(seen["start_new_session"])
        self.assertEqual(seen["stdin"], subprocess.DEVNULL)

    def test_it_watches_whether_the_new_run_took_the_lock(self):
        self.held("d" * 32, 104)
        state, info = cron_setup.confirm_start(self.data_dir, FakeProc(), "a" * 32, smvwp.__version__,
                                               timeout=0)
        self.assertEqual((state, info.run_id), (cron_setup.STARTED, "d" * 32))
        # 옛 실행이 아직 쥐고 있으면 기다리는 중 - 띄운 것이 곧 끝났으면 그 끝 코드.
        self.assertEqual(cron_setup.confirm_start(self.data_dir, FakeProc(), "d" * 32, smvwp.__version__,
                                                  timeout=0), (cron_setup.WAITING, None))
        self.assertEqual(cron_setup.confirm_start(self.data_dir, FakeProc(code=3), "d" * 32,
                                                  smvwp.__version__, timeout=0), (cron_setup.ENDED, 3))


class CronCommandTests(_Folder):
    def setUp(self):
        super().setUp()
        self.written = []
        self.steps = []
        self.launched = []
        self.night = True
        self.wait_outcome = cron_setup.FREE
        # 다 못 기다렸는데 잠금은 비었다 - 멈춘 스캔이 마무리(요약 · 헬스체크 · 보고서) 중.
        self.unlock_at_timeout = False
        self.current = cron_setup.Crontab(lines=["0 1 * * * /usr/bin/backup.sh"])

        def fake_wait(data_dir, holder, *a, **k):
            self.steps.append(("wait", holder.run_id))
            if self.wait_outcome == cron_setup.FREE or (
                    self.wait_outcome == cron_setup.TIMEOUT and self.unlock_at_timeout):
                scan_lock.lock_file(data_dir).unlink()
            return self.wait_outcome

        self.prepare_error = None

        def fake_prepare(args):
            self.steps.append(("prepare", Path(args.data_dir), args.inside_cron))
            if self.prepare_error is not None:
                raise self.prepare_error
            return 0

        def fake_launch(command, *a, **k):
            self.steps.append(("launch", command))
            self.launched.append(command)
            return FakeProc()

        for target, value in (
                ("smvwp.cron_setup.read_crontab", lambda *a, **k: self.current),
                ("smvwp.cron_setup.running_processes", lambda *a, **k: []),
                ("smvwp.cron_setup.write_crontab", lambda text, *a, **k: self.written.append(text)),
                ("smvwp.cron_setup.nice_prefix", lambda *a, **k: ""),
                ("smvwp.cron_setup.wait_for_stop", fake_wait),
                ("smvwp.cron_setup.launch", fake_launch),
                ("smvwp.cron_setup.in_night_window", lambda *a, **k: self.night),
                ("smvwp.cron_setup.START_CHECK_SECONDS", 0),
                ("smvwp_cli.command_prepare", fake_prepare)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def same_lines(self):
        return cron_setup.Crontab(lines=list(cron_setup.desired_lines(
            os.environ.get("STORAGE_MANAGER_PYTHON_BIN") or sys.executable,
            str(ROOT), str(self.data_dir.resolve()), prefix="").values()))

    def hold(self, run_id="c" * 32, **kwargs):
        patcher = patch.object(scan_lock, "_pid_alive", lambda pid: True)
        patcher.start()
        self.addCleanup(patcher.stop)
        write_lock(self.data_dir, run_id, **kwargs)

    def run_cron(self, *argv, user="jioh", tty=False, wait=True):
        """`wait` 면 `--wait` - 멈추기 기다림 · 준비 · 다시 띄우기를 앞에서 (뒤에서 하는 것도 같은 길)."""

        out = io.StringIO()
        with as_user(user), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                patch.object(sys.stdin, "isatty", lambda: tty, create=True):
            code = smvwp_cli.main(["cron", *argv, *(["--wait"] if wait else []),
                                   "--data-dir", str(self.data_dir)])
        return code, out.getvalue()

    # -- 뒤에서 이어 하기 (2026-12-13) --

    def behind(self):
        """넘긴 명령에서 넘길 것 파일을 찾아, 띄운 프로세스가 하듯 돌린다."""

        command = [c for c in self.launched if "--finish-from" in c][-1]
        state = Path(command.split("--finish-from ", 1)[1].split(" ", 1)[0])
        out = io.StringIO()
        with as_user("jioh"), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = smvwp_cli.main(["cron", "--finish-from", str(state), "--data-dir", str(self.data_dir)])
        return code, out.getvalue(), state

    def test_the_terminal_is_free_at_once_and_the_rest_goes_on_behind(self):
        """2026-12-13 사용자 "setup_cron.csh 를 돌리면 15분 넘게 기다려 run.csh 실행하는 걸 잊을 정도" -
        앞에서는 줄 걸기와 안전 중지 요청만. 기다림 · 준비 · 다시 띄우기는 새 세션의 프로세스가."""

        self.hold()
        code, said = self.run_cron(wait=False)
        self.assertEqual(code, 0, said)
        self.assertEqual(len(self.written), 1)
        self.assertTrue(scan_lock.is_stop_requested(self.data_dir, "c" * 32))
        self.assertEqual([step[0] for step in self.steps], ["launch"])     # 기다리지도 준비하지도 않음
        data = str(self.data_dir.resolve())
        self.assertIn("/smvwp_cli.py cron --finish-from ", self.launched[0])
        self.assertTrue(self.launched[0].endswith(f"--data-dir {data} >> {data}/logs/setup_cron.log 2>&1"),
                        self.launched[0])
        self.assertNotIn("nice", self.launched[0])
        self.assertIn("이제 창을 열어도 됩니다: ./run.csh", said)
        self.assertIn(f"tail -f {data}/logs/setup_cron.log", said)
        self.assertIn("== 끝 ==", said)

        code, logged, state = self.behind()
        self.assertEqual(code, 0, logged)
        self.assertEqual([step[0] for step in self.steps], ["launch", "wait", "prepare", "launch"])
        self.assertEqual(self.steps[1], ("wait", "c" * 32))
        self.assertEqual(self.steps[2], ("prepare", self.data_dir.resolve(), True))
        self.assertIn(f"/smvwp_cli.py scan --wait-lock {int(cron_setup.RESTART_WAIT_SECONDS)} ", self.launched[1])
        self.assertIn("== setup_cron 뒤에서 이어 하기", logged)
        self.assertIn("밤 상세 스캔 다시 띄움", logged)
        self.assertFalse(state.exists())
        self.assertIsNone(cron_setup.running_behind(self.data_dir))

    def test_nothing_running_still_hands_the_prepare_over(self):
        code, said = self.run_cron(wait=False)
        self.assertEqual(code, 0, said)
        self.assertEqual([step[0] for step in self.steps], ["launch"])
        code, logged, _state = self.behind()
        self.assertEqual([step[0] for step in self.steps], ["launch", "prepare"])

    def test_a_second_run_while_one_is_still_behind_waits_its_turn(self):
        self.hold()
        cron_setup.mark_behind(self.data_dir, 4242)        # 앞서 넘긴 것 (hold 가 PID 를 산 것으로 본다)
        code, said = self.run_cron(wait=False)
        self.assertIn("앞서 돌린 setup_cron 이 아직 이어 하는 중입니다 (PID 4242)", said)
        self.assertEqual([step[0] for step in self.steps], ["launch"])
        naps = []

        def nap(seconds):
            naps.append(seconds)
            cron_setup.clear_behind(self.data_dir, 4242)     # 앞의 것이 끝남

        with patch("smvwp.cron_setup.time.sleep", nap):
            code, logged, _state = self.behind()
        self.assertTrue(naps)
        self.assertIn("끝나기를 기다립니다", logged)
        self.assertEqual([step[0] for step in self.steps], ["launch", "wait", "prepare", "launch"])

    def test_if_it_cannot_hand_over_it_does_it_all_here(self):
        self.hold()
        fake = cron_setup.launch

        def refuse_behind(command, *a, **k):
            if "--finish-from" in command:
                raise OSError("sh 없음")
            return fake(command, *a, **k)

        with patch("smvwp.cron_setup.launch", refuse_behind):
            code, said = self.run_cron(wait=False)
        self.assertEqual(code, 0, said)
        self.assertIn("넘기지 못했습니다 (sh 없음) - 여기서 끝까지 합니다", said)
        self.assertEqual([step[0] for step in self.steps], ["wait", "prepare", "launch"])
        self.assertEqual(list((self.data_dir / "view").glob(cron_setup.BEHIND_STATE_PREFIX + "*")), [])

    def test_show_says_one_is_going_on_behind(self):
        with patch.object(scan_lock, "_pid_alive", lambda pid: True):
            cron_setup.mark_behind(self.data_dir, 4242)
            code, said = self.run_cron("--show", user="kim", wait=False)
        self.assertEqual(code, 0, said)
        self.assertIn("setup_cron 이 뒤에서 이어 하는 중 - PID 4242", said)
        self.assertIn("setup_cron.log", said)

    def test_a_mark_left_by_a_dead_or_long_gone_run_is_ignored(self):
        from datetime import datetime, timedelta, timezone

        cron_setup.mark_behind(self.data_dir, 4242)
        with patch.object(scan_lock, "_pid_alive", lambda pid: False):
            self.assertIsNone(cron_setup.running_behind(self.data_dir))
        with patch.object(scan_lock, "_pid_alive", lambda pid: True):
            self.assertEqual(cron_setup.running_behind(self.data_dir)["pid"], 4242)
            later = datetime.now(timezone.utc) + timedelta(seconds=cron_setup.BEHIND_STALE_SECONDS + 60)
            self.assertIsNone(cron_setup.running_behind(self.data_dir, now=later))
        # 다른 장비의 것은 PID 를 못 보므로 시각으로만
        path = self.data_dir / "view" / cron_setup.BEHIND_MARK
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["host"] = "other-host"
        path.write_text(json.dumps(raw), encoding="utf-8")
        with patch.object(scan_lock, "_pid_alive", lambda pid: False):
            self.assertIsNotNone(cron_setup.running_behind(self.data_dir))
        cron_setup.clear_behind(self.data_dir, 1)           # 남의 표시는 지우지 않는다
        self.assertTrue(path.exists())
        cron_setup.clear_behind(self.data_dir, 4242)
        self.assertFalse(path.exists())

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

    def test_one_run_stops_waits_prepares_and_restarts_on_the_new_version(self):
        """2026-12-09 "setup_cron.csh 만 실행하면 이전 crontab 조회해서 멈추게 하고 재기동까지
        한 번에, 선택권 없이" - 예전에는 중지 요청만 하고 끝났다 (밤 스캔은 다음 22:00 까지 없음)."""

        self.hold()
        with patch("builtins.input", side_effect=AssertionError("묻지 않아야 함")):
            code, said = self.run_cron(tty=True)
        self.assertEqual(code, 0, said)
        self.assertEqual(len(self.written), 1)
        self.assertTrue(scan_lock.is_stop_requested(self.data_dir, "c" * 32))
        self.assertEqual(scan_lock.read_stop_request(self.data_dir)["by"], cron_setup.SETUP_CRON_BY)
        self.assertIn("cron 이 띄운 것", said)
        self.assertIn("안전 중지를 요청했습니다", said)
        data = str(self.data_dir.resolve())
        self.assertEqual([step[0] for step in self.steps], ["wait", "prepare", "launch"])
        self.assertEqual(self.steps[0], ("wait", "c" * 32))
        self.assertEqual(self.steps[1], ("prepare", self.data_dir.resolve(), True))
        self.assertIn(f"/smvwp_cli.py scan --wait-lock {int(cron_setup.RESTART_WAIT_SECONDS)} --data-dir {data} "
                      f">> {data}/logs/nightly_scan_cron.log 2>&1", self.launched[0])
        self.assertIn("PID 777", said)
        self.assertIn("밤 상세 스캔 다시 띄움", said)
        self.assertIn("== 끝 ==", said)

    def test_the_same_lines_and_a_cron_scan_still_stop_and_come_back(self):
        """줄이 그대로여도 (같은 폴더에 새 판을 풀었을 때) 멈추고 새 판으로 다시 띄운다."""

        self.current = self.same_lines()
        self.hold()
        self.night = False
        code, said = self.run_cron()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.written, [])
        self.assertIn("그대로 - 이미 이대로 걸려 있습니다", said)
        self.assertTrue(scan_lock.is_stop_requested(self.data_dir, "c" * 32))
        self.assertEqual(len(self.launched), 1)
        self.assertIn("/smvwp_cli.py scan --daytime --wait-lock ", self.launched[0])

    def test_same_lines_and_nothing_running_still_prepare_and_start_nothing(self):
        self.current = self.same_lines()
        with patch("builtins.input", side_effect=AssertionError("묻지 않아야 함")):
            code, said = self.run_cron(tty=True)
        self.assertEqual(code, 0, said)
        self.assertEqual(self.written, [])
        self.assertEqual([step[0] for step in self.steps], ["prepare"])
        self.assertNotIn("다시 띄우기", said)

    def test_a_scan_slow_to_stop_is_taken_over_by_a_patient_restart(self):
        """다 못 기다리면 준비는 건너뛰고, 다시 띄운 스캔이 잠금을 오래 기다렸다가 이어받는다."""

        self.hold()
        self.wait_outcome = cron_setup.TIMEOUT
        code, said = self.run_cron()
        self.assertEqual(code, 0, said)
        self.assertEqual([step[0] for step in self.steps], ["wait", "launch"])
        self.assertIn("건너뜀 - 상세 스캔이 돌고 있습니다", said)
        self.assertIn(f"--wait-lock {int(cron_setup.RESTART_LONG_WAIT_SECONDS)} ", self.launched[0])
        self.assertIn("잠금이 비기를 기다리는 중", said)

    def test_a_scan_still_wrapping_up_at_the_timeout_is_not_prepared_alongside(self):
        """2026-12-11 실기 - 15분을 다 기다리고 보니 잠금은 비었지만 멈춘 스캔이 아직 마무리(헬스체크
        대조 · 보고서) 중이었다. 준비가 같은 일을 나란히 해 'DB 맞추기 132.9초 · 헬스체크 430초' - 둘이
        서로의 잠금을 기다렸다. 그 마무리가 남길 것을 준비가 또 하지 않는다."""

        self.hold()
        self.wait_outcome = cron_setup.TIMEOUT
        self.unlock_at_timeout = True
        code, said = self.run_cron()
        self.assertEqual(code, 0, said)
        self.assertEqual([step[0] for step in self.steps], ["wait", "launch"])
        self.assertIn("건너뜀 - 멈춘 스캔이 아직 마무리", said)
        self.assertIn(f"PID {os.getpid()}", said)

    def test_nothing_is_restarted_when_this_version_already_took_over_or_day_scans_are_off(self):
        self.hold()
        self.wait_outcome = cron_setup.TAKEN
        code, said = self.run_cron()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.launched, [])
        self.assertIn("이 판의 다른 실행이 이어 돌고 있습니다", said)

        self.steps.clear()
        self.wait_outcome = cron_setup.FREE
        self.config.settings.daytime_scan = False
        config_module.save_config(self.data_dir, self.config)
        self.night = False
        self.hold()
        code, said = self.run_cron()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.launched, [])
        self.assertIn("낮 스캔이 꺼져 있습니다", said)

    def test_a_prepare_that_blows_up_does_not_stop_the_restart(self):
        """2026-12-09 실기 - 준비의 "database is locked" 가 명령을 끝내 멈춘 스캔이 다시 뜨지 않았다."""

        import sqlite3

        self.hold()
        self.prepare_error = sqlite3.OperationalError("database is locked")
        with self.assertLogs("smvwp_cli", level="ERROR"):
            code, said = self.run_cron()
        self.assertEqual(code, 0, said)
        self.assertEqual([step[0] for step in self.steps], ["wait", "prepare", "launch"])
        self.assertIn("준비 중 오류 (OperationalError: database is locked) - 이어서 갑니다", said)
        self.assertIn("== 끝 ==", said)

    def test_the_next_run_brings_back_a_scan_an_earlier_one_stopped(self):
        scan_lock.request_stop(self.data_dir, "e" * 32, by=cron_setup.SETUP_CRON_BY)
        self.current = self.same_lines()
        code, said = self.run_cron()
        self.assertEqual(code, 0, said)
        self.assertEqual([step[0] for step in self.steps], ["prepare", "launch"])
        self.assertIn("지난 setup_cron 이 멈춘 스캔(run eeeeeeee)이 다시 뜨지 않았습니다", said)
        self.assertIn("/smvwp_cli.py scan --wait-lock ", self.launched[0])

        # 사람이 건 중지(`scan --stop`, 창의 멈춤)는 그대로 둔다.
        self.steps.clear()
        self.launched.clear()
        scan_lock.request_stop(self.data_dir, "f" * 32)
        code, said = self.run_cron()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.launched, [])

    def test_there_is_no_keep_running_choice_any_more(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            smvwp_cli.build_parser().parse_args(["cron", "--keep-running"])

    def test_a_restarted_scan_waits_for_the_lock_as_long_as_it_is_told(self):
        seen = []

        def fake_run(data_dir, config, **kwargs):
            seen.append(kwargs["lock_wait_seconds"])
            from smvwp import nightly_scan

            return nightly_scan.RunSummary(started=False, status=nightly_scan.STATUS_NOT_STARTED, reason="x")

        with patch("smvwp.nightly_scan.run_nightly_scan", fake_run), \
                patch.object(smvwp_cli, "scan_logging", lambda: None), as_user("jioh"), \
                contextlib.redirect_stdout(io.StringIO()):
            for argv in (["--wait-lock", "600"], [], ["--daytime"], ["--daytime", "--wait-lock", "7200"]):
                smvwp_cli.main(["scan", *argv, "--data-dir", str(self.data_dir)])
        from smvwp import nightly_scan

        self.assertEqual(seen, [600.0, nightly_scan.DEFAULT_LOCK_WAIT_SECONDS, 0.0, 7200.0])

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


class BehindProcessTests(_Folder):
    """뒤에서 이어 하는 프로세스를 정말로 띄워 본다 (2026-12-13) - 넘길 것을 읽고, 준비하고, 끝 줄까지."""

    def handover(self):
        # 띄운 프로세스는 setup_cron 을 돌린 관리자로 돈다 - 시험에서는 이 OS 계정을 관리자로.
        self.config.settings.admin_users = f"jioh, {ORIGINAL_CURRENT_USER()}"
        config_module.save_config(self.data_dir, self.config)
        (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        return cron_setup.save_handover(self.data_dir, None, False, "", {}, sys.executable, str(ROOT))

    def test_the_process_behind_reads_the_handover_and_goes_to_the_end(self):
        state = self.handover()
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "smvwp_cli.py"), "cron", "--finish-from", str(state),
                               "--data-dir", str(self.data_dir)], capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("== setup_cron 뒤에서 이어 하기", done.stdout)
        self.assertIn("준비 끝", done.stdout)
        self.assertIn("== 끝 (", done.stdout)
        self.assertFalse(state.exists())
        self.assertFalse((self.data_dir / "view" / cron_setup.BEHIND_MARK).exists())

    @unittest.skipUnless(os.name == "posix", "/bin/sh 로 띄운다")
    def test_launched_like_setup_cron_it_writes_the_log(self):
        state = self.handover()
        proc = cron_setup.launch(cron_setup.behind_command(sys.executable, str(ROOT), str(self.data_dir), state))
        self.assertEqual(proc.wait(timeout=300), 0)
        log = Path(cron_setup.behind_log(self.data_dir)).read_text(encoding="utf-8")
        self.assertIn("== setup_cron 뒤에서 이어 하기", log)
        self.assertIn("== 끝 (", log)


class SetupScriptTests(unittest.TestCase):
    def test_the_script_hands_over_to_the_cli_and_can_still_remove_without_python(self):
        script = (ROOT / "setup_cron.csh").read_text(encoding="utf-8")
        self.assertIn('smvwp_cli.py" cron', script)
        self.assertIn("$argv:q", script)
        self.assertIn('"$argv[1]" == "--remove"', script)
        self.assertIn("--wait", script)             # 2026-12-13 - 끝까지 여기서 볼 때
        for _key, marker in cron_status.ENTRY_MARKERS:
            self.assertIn(marker, script)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
