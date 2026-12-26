"""끝을 못 내고 사라진 밤 스캔을 15분 수집이 다시 띄운다 (`revive`, 2026-12-26).

밤 스캔은 22시에 한 번만 떠서, 그 실행이 죽으면 시간창이 몇 시간 남았든 다음 22시까지 아무것도 돌지 않았다."""

import contextlib
import io
import logging
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import smvwp_cli
from smvwp import config as config_module
from smvwp import cron_setup, loadtest_mark, nightly_scan, revive, scan_lock, scan_store

NIGHT = datetime(2026, 11, 10, 22, 0)        # 화요일 22시 - 앞뒤에 쉬는 날이 없다


class World(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name) / "data"
        self.data_dir.mkdir()
        self.settings = config_module.load_config(self.data_dir).settings
        self.launched = []
        lines = cron_setup.desired_lines("/opt/py", "/app", str(self.data_dir), prefix="nice -n 10 ")
        self.crontab = cron_setup.Crontab(["MAILTO=x", *lines.values()])
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def run_row(self, begins, ends=None, status="running", note=None, picked=None, trigger="cron"):
        """밤 실행 하나의 기록 - 때는 22시부터 몇 분."""

        def stamp(minutes):
            return None if minutes is None else (
                NIGHT + timedelta(minutes=minutes)).astimezone(timezone.utc).isoformat()

        with scan_store.session(self.data_dir) as conn:
            conn.execute("INSERT INTO scan_runs (run_id, triggered_by, started_at, ended_at, status, end_note, picked) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (f"run{begins}", trigger, stamp(begins), stamp(ends), status, note, picked))
            conn.commit()

    def check(self, minutes=90, crontab=None):
        return revive.check(self.data_dir, self.settings, NIGHT + timedelta(minutes=minutes),
                            crontab or self.crontab, self.launched.append)


class WhenTests(World):
    def test_a_run_that_vanished_is_started_again_like_cron_would(self):
        self.run_row(0)
        said = self.check()
        self.assertIn("다시 띄웠습니다", said)
        self.assertEqual(self.launched, [
            f"nice -n 10 /opt/py /app/smvwp_cli.py scan --data-dir {self.data_dir} "
            f">> {self.data_dir}/logs/nightly_scan_cron.log 2>&1"])

    def test_what_counts_as_not_finished(self):
        for name, rows, again in (
            ("22시에 못 떴다", [], True),
            ("죽었다", [dict(begins=0)], True),
            ("다음 실행이 죽은 줄로 적었다", [dict(begins=0, ends=20, status="error", note="killed")], True),
            ("오류로 끝났다", [dict(begins=0, ends=20, status="error", note="error|E-X-OE")], True),
            ("창이 열려 있는데 다 못 돌고 끝났다", [dict(begins=0, ends=20, status="paused", note="window")], True),
            ("돌리던 창을 닫았다", [dict(begins=0, ends=20, status="stopped", note="stop|closed jioh@a")], True),
            ("setup_cron 이 멈추고 못 띄웠다",
             [dict(begins=0, ends=60, status="stopped", note="stop|setup_cron jioh@a")], True),
            ("setup_cron 이 곧 띄울 것이다",
             [dict(begins=0, ends=80, status="stopped", note="stop|setup_cron jioh@a")], False),
            ("다 끝냈다", [dict(begins=0, ends=60, status="completed")], False),
            ("다시 띄운 것이 다 끝냈다",
             [dict(begins=0, ends=20, status="error", note="killed"), dict(begins=30, ends=80, status="completed")],
             False),
            ("사람이 창에서 멈췄다", [dict(begins=0, ends=20, status="stopped", note="stop|gui jioh@a")], False),
            ("사람이 터미널에서 멈췄다",
             [dict(begins=0, ends=20, status="stopped", note="stop|terminal jioh@a")], False),
            ("누군가 잠금을 가져갔다", [dict(begins=0, ends=20, status="stopped", note="lock_lost")], False),
            ("밤 스캔이 죽은 뒤 사람이 고른 계정만 쟀다",
             [dict(begins=0, ends=20, status="error", note="killed"),
              dict(begins=30, ends=50, status="completed", picked=1, trigger="gui")], True),
            ("다 끝낸 뒤 사람이 고른 계정을 재다 멈췄다",
             [dict(begins=0, ends=20, status="completed"),
              dict(begins=30, ends=50, status="stopped", note="stop|gui jioh@a", picked=1, trigger="gui")], False),
            ("어젯밤 것은 보지 않는다", [dict(begins=-24 * 60, ends=-20 * 60, status="completed")], True),
        ):
            with self.subTest(name):
                self.launched.clear()
                with scan_store.session(self.data_dir) as conn:
                    conn.execute("DELETE FROM scan_runs")
                    conn.commit()
                revive.state_path(self.data_dir).unlink(missing_ok=True)
                for row in rows:
                    self.run_row(**row)
                self.assertEqual((bool(self.check()), len(self.launched)), (again, int(again)))

    def test_only_while_the_night_is_open_and_long_enough(self):
        for minutes, again in ((-60, False), (20, False), (31, True), (7 * 60 + 29, True), (7 * 60 + 40, False),
                               (9 * 60, False)):
            with self.subTest(minutes=minutes):
                self.launched.clear()
                revive.state_path(self.data_dir).unlink(missing_ok=True)
                self.check(minutes)
                self.assertEqual(len(self.launched), int(again))

    def test_a_weekend_is_one_window(self):
        """금요일 밤에 뜬 것이 토요일 낮에 죽었다 - 토요일 22시까지 기다리지 않는다."""

        self.settings.detail_scan_weekend_through = True
        friday = 3 * 24 * 60
        self.run_row(friday, friday + 600, "error", "killed")
        self.check(friday + 15 * 60)
        self.assertEqual(len(self.launched), 1)

    def test_it_does_not_run_into_the_line_itself(self):
        """토 · 일 22시에도 밤 줄이 뜬다 - 그 앞뒤로는 cron 의 차례다."""

        self.settings.detail_scan_weekend_through = True
        friday = 3 * 24 * 60
        self.run_row(friday, friday + 600, "error", "killed")
        saturday = friday + 24 * 60
        for minutes, again in ((saturday - 15, False), (saturday, False), (saturday + 15, False), (saturday + 45, True)):
            with self.subTest(minutes=minutes - saturday):
                self.launched.clear()
                revive.state_path(self.data_dir).unlink(missing_ok=True)
                self.check(minutes)
                self.assertEqual(len(self.launched), int(again))

    def test_a_window_that_opens_at_another_hour(self):
        """시간창을 옮겼는데 줄은 22시 그대로다 - 줄의 차례가 아직이면 기다리고, 창이 열리기 전에 지나갔으면 띄운다."""

        for start, minutes, again in ((20, -60, False), (20, 15, False), (20, 45, True), (23, 45, False), (23, 95, True)):
            with self.subTest(start=start, minutes=minutes):
                self.settings.detail_scan_window_start_hour = start
                self.launched.clear()
                revive.state_path(self.data_dir).unlink(missing_ok=True)
                self.check(minutes)
                self.assertEqual(len(self.launched), int(again))

    def test_not_while_someone_is_at_work(self):
        self.run_row(0)
        with patch.object(scan_lock, "is_locked", return_value=True):
            self.assertEqual(self.check(), "")
        with patch.object(cron_setup, "running_behind", return_value={"pid": 1}):
            self.assertEqual(self.check(), "")
        with patch.object(loadtest_mark, "running", return_value={"pid": 1}):
            self.assertEqual(self.check(), "")
        self.assertEqual(self.launched, [])
        self.assertTrue(self.check())

    def test_no_line_no_start(self):
        """밤 줄을 지웠거나 꺼 두었으면 그것이 사람의 뜻이다. 다른 데이터 폴더의 줄도 우리 것이 아니다."""

        self.run_row(0)
        other = cron_setup.desired_lines("/opt/py", "/app", "/other/data")
        for name, lines in (
            ("없음", [line for line in self.crontab.lines if cron_setup.MARKERS["nightly"] not in line]),
            ("꺼 둠", ["#" + line for line in self.crontab.lines]),
            ("다른 폴더", list(other.values())),
        ):
            with self.subTest(name):
                self.assertEqual(self.check(crontab=cron_setup.Crontab(lines)), "")
        self.assertEqual(self.check(crontab=cron_setup.Crontab(ok=False, error="못 읽음")), "")
        self.assertEqual((self.launched, revive.state_path(self.data_dir).exists()), ([], False))

    def test_less_and_less_often_and_only_so_many_times(self):
        """뜨자마자 죽는 것을 밤새 15분마다 되풀이하지 않는다."""

        self.settings.detail_scan_weekend_through = True
        friday = 3 * 24 * 60
        at = [minutes - friday for minutes in range(friday, friday + 48 * 60, 15)
              if self.check(minutes)]
        self.assertEqual(at, [30, 45, 75, 135, 255, 495])
        self.run_row(friday + 7 * 24 * 60)
        self.assertTrue(self.check(friday + 7 * 24 * 60 + 60), "다음 시간창에는 처음부터 센다")

    def test_a_file_that_cannot_be_written_means_no_start(self):
        """몇 번째인지 못 적으면 띄우지 않는다 - 끝없이 되풀이하게 된다."""

        self.run_row(0)
        with patch("smvwp.atomic.write_json", side_effect=OSError(28, "No space left on device")), \
                self.assertRaises(OSError):
            self.check()
        self.assertEqual(self.launched, [])


class CollectTests(World):
    def collect(self, **patches):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(revive, "datetime", wraps=datetime) as clock, \
                patch.object(cron_setup, "read_crontab", return_value=self.crontab), \
                patch.object(cron_setup, "launch", self.launched.append), \
                contextlib.ExitStack() as stack, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            clock.now.side_effect = lambda *_args: NIGHT + timedelta(minutes=90)
            for target, value in patches.items():
                stack.enter_context(patch.object(revive, target, value))
            code = smvwp_cli.main(["collect", "--data-dir", str(self.data_dir)])
        return code, out.getvalue(), err.getvalue()

    def test_the_collector_does_it(self):
        self.run_row(0)
        code, out, _err = self.collect()
        self.assertEqual((code, len(self.launched)), (0, 1))
        self.assertIn("다시 띄웠습니다", out)

    def test_a_look_that_fails_does_not_cost_the_collection(self):
        def fails(*_args, **_kwargs):
            raise OSError("못 읽음")

        code, out, err = self.collect(check=fails)
        self.assertEqual(code, 0)
        self.assertIn("수집 완료", out)
        self.assertIn("다음 수집이 다시 봅니다", err)


class WholeNightTests(World):
    def test_the_night_goes_on_where_it_died(self):
        """둘째 계정을 재다 프로세스가 사라졌다 - 다시 띄운 실행이 첫 계정은 건너뛰고 나머지를 끝낸다."""

        config = config_module.load_config(self.data_dir)
        config.settings.nightly_parallel_accounts = config.settings.weekend_parallel_accounts = 1
        config.settings.night_load_guard = False
        for name in ("a", "b", "c"):
            folder = Path(self.data_dir).parent / name / "f"
            folder.mkdir(parents=True)
            (folder / "x").write_bytes(b"x" * 9000)
            config_module.add_account(config, name, str(folder.parent), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, config)
        measured, died = [], []
        real = nightly_scan._process_account

        class Killed(BaseException):
            pass

        def process(conn, data_dir, account, *args):
            if account.name == "b" and not died:
                died.append(account.name)
                raise Killed()
            measured.append(account.name)
            return real(conn, data_dir, account, *args)

        def scan(minutes):
            return nightly_scan.run_nightly_scan(self.data_dir, config, baseline_warmup_seconds=0,
                                                 clock=lambda: NIGHT + timedelta(minutes=minutes))

        def nothing(*_args, **_kwargs):
            return None

        stamp = (NIGHT + timedelta(minutes=1)).astimezone(timezone.utc).isoformat()
        with patch.object(nightly_scan, "_process_account", process), \
                patch.object(nightly_scan.scan_store.runs, "utc_now_iso", return_value=stamp):
            # 프로세스가 사라졌으니 끝을 적지 못한다 (잠금 파일은 남아도 PID 가 죽었다)
            with patch.object(nightly_scan, "_close_run", nothing), patch.object(nightly_scan, "_close_journal", nothing), \
                    self.assertRaises(Killed):
                scan(0)
            self.assertTrue(self.check(45))
            summary = scan(46)
        self.assertEqual(measured, ["a", "b", "c"])
        self.assertEqual({item.account_name: item.baseline_status for item in summary.accounts},
                         {"a": "skipped", "b": "done", "c": "done"})
        self.assertEqual(self.check(120), "")


if __name__ == "__main__":
    unittest.main()
