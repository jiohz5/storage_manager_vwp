"""낮에도 돈다 - 약하게, 부하가 오르면 쉬고, 이번 하루에 못 끝낸 계정만. 그리고 밤에는 세게.

예전에는 22~06시에만, 볼륨 하나씩 돌았다. 수십 TB 계정 10개 남짓에 한 바퀴가 며칠이라
데이터가 믿기 어려웠고, 낮에는 장비가 놀았다. 스캔 중 부하는 끝나야 저장돼 아무도 못 봤다."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import loadstat, loadwatch, nightly_scan, scan_store, scan_window, servermon
from tests.test_scan_load import _ScanHarness


def mount(point="/vol/a", ops=5000.0, rtt=1.0):
    return SimpleNamespace(mount_point=point, ops_per_second=ops, avg_rtt_ms=rtt)


def sample(others=10.0, blocked=0, rtt=1.0, memory=40.0, ours=150.0, cpus=8):
    value = servermon.ServerSample(sampled_at="2026-12-02T03:00:00+00:00", interval_seconds=60.0,
                                   cpu_count=cpus, cpu_busy_percent=others + ours / cpus,
                                   cpu_iowait_percent=2.0, load_avg_1m=3.0,
                                   memory_used_percent=memory, scan_cpu_percent=ours)
    value.blocked_others = blocked
    value.blocked_ours = 3
    value.mounts = [mount(rtt=rtt)]
    return value


class JudgeTests(unittest.TestCase):
    settings = config_module.Settings()

    def test_three_levels(self):
        self.assertEqual(loadwatch.judge(sample(), self.settings).level, loadwatch.LEVEL_OK)
        self.assertEqual(loadwatch.judge(sample(others=35), self.settings).level, loadwatch.LEVEL_WATCH)
        busy = loadwatch.judge(sample(rtt=25), self.settings)
        self.assertEqual(busy.level, loadwatch.LEVEL_BUSY)
        self.assertIn("NFS 왕복", busy.reasons[0])
        self.assertEqual(loadwatch.judge(sample(blocked=5), self.settings).level, loadwatch.LEVEL_BUSY)

    def test_others_cpu_does_not_count_our_own(self):
        """우리 스캔이 코어 넷을 써도 '남 CPU' 는 남의 몫만 - 밤에 세게 돌아도 과부하로 안 친다."""

        loud = sample(others=5.0, ours=400.0, cpus=8)
        self.assertEqual(loadwatch.judge(loud, self.settings).level, loadwatch.LEVEL_OK)

    def test_the_line_has_what_a_person_compares_with_top(self):
        text = loadwatch.line(sample(rtt=25), loadwatch.judge(sample(rtt=25), self.settings),
                              running=2, done=3, total=10, mode="밤")
        for part in ("[밤]", "도는 묶음 2", "끝난 계정 3/10", "우리 CPU 1.5코어/8", "남 CPU 10%",
                     "NFS 5.0k ops/s", "/vol/a", "판정 과부하"):
            self.assertIn(part, text)


class DayGateTests(unittest.TestCase):
    def watch_with(self, levels):
        watch = loadwatch.Watch(config_module.Settings(), emit=lambda text: None)
        seq = iter(levels)
        watch.verdict = lambda: loadwatch.Verdict(next(seq, loadwatch.LEVEL_OK), ["남 CPU 90%"])
        return watch

    def test_waits_while_busy_and_goes_on_when_it_settles(self):
        naps = []
        gate = loadwatch.DayGate(self.watch_with(["busy", "busy", "busy", "ok"]),
                                 lambda: False, lambda: False, sleep=naps.append)
        gate.wait()
        self.assertEqual(gate.pauses, 1)
        self.assertEqual(len(naps), 2)

    def test_a_stop_ends_the_wait(self):
        gate = loadwatch.DayGate(self.watch_with(["busy"] * 50), lambda: True, lambda: False,
                                 sleep=lambda s: self.fail("멈춤 요청이 오면 더 자지 않는다"))
        gate.wait()

    def test_no_sample_yet_means_go(self):
        watch = loadwatch.Watch(config_module.Settings(), emit=lambda text: None)
        gate = loadwatch.DayGate(watch, lambda: False, lambda: False, sleep=lambda s: self.fail())
        gate.wait()
        self.assertEqual(gate.pauses, 0)


class RecorderHookTests(unittest.TestCase):
    def test_every_server_sample_reaches_the_hook_and_is_saved_once(self):
        seen = []
        monitor = SimpleNamespace(prime=lambda: None, sample=lambda: sample())
        recorder = loadstat.Recorder(interval_seconds=1.0, server_monitor=monitor,
                                     server_interval_seconds=1.0, on_server_sample=seen.append)
        recorder.tick_once()
        recorder.tick_once()
        self.assertEqual(len(seen), 2)
        first, servers = recorder.take_unsaved()
        self.assertEqual((len(first), len(servers)), (2, 2))
        recorder.tick_once()
        again, servers = recorder.take_unsaved()
        self.assertEqual((len(again), len(servers)), (1, 1), "보낸 것은 다시 보내지 않는다")


class LoadSaverTests(unittest.TestCase):
    def test_samples_reach_the_db_while_the_scan_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            with scan_store.session(data_dir) as conn:
                scan_store.start_run(conn, "r1", "cron")
            quiet = sample()
            quiet.mounts = []
            # 표본 때는 지금으로 - 박아 둔 날짜(12-02)면 다음 날부터 '한 시간 안' 에 안 든다.
            quiet.sampled_at = datetime.now(timezone.utc).isoformat()
            monitor = SimpleNamespace(prime=lambda: None, sample=lambda: quiet)
            recorder = loadstat.Recorder(interval_seconds=1.0, server_monitor=monitor,
                                         server_interval_seconds=1.0)
            saver = nightly_scan._LoadSaver(data_dir, "r1", interval=0.0)
            saver.recorder = recorder
            recorder.tick_once()
            saver.maybe()
            since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            with scan_store.session(data_dir) as conn:
                self.assertEqual(len(scan_store.server_samples(conn, since=since, limit=10)), 1)


class CycleKeyTests(unittest.TestCase):
    def test_a_day_belongs_to_the_night_that_ended_this_morning(self):
        key = scan_window.cycle_key
        self.assertEqual(key(datetime(2026, 12, 1, 14, 0), 22, 6), "2026-12-01")
        self.assertEqual(key(datetime(2026, 12, 1, 3, 0), 22, 6), "2026-12-01")
        self.assertEqual(key(datetime(2026, 12, 1, 23, 0), 22, 6), "2026-12-02")


class DaytimeRunTests(_ScanHarness, unittest.TestCase):
    # 2026-11-30 은 월요일.
    MONDAY_NOON = datetime(2026, 11, 30, 12, 0)

    def setUp(self):
        super().setUp()
        self.config.settings.detail_scan_weekend_through = False
        patcher = patch.object(loadwatch.DayGate, "POLL_SECONDS", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_daytime_runs_gently(self):
        used = []
        real = nightly_scan._process_account

        def spy(conn, data_dir, account, settings, *args, **kwargs):
            used.append((settings.checkpoint_workers, settings.detail_task_timeout_seconds))
            return real(conn, data_dir, account, settings, *args, **kwargs)

        with patch.object(nightly_scan, "_process_account", side_effect=spy):
            summary = self._run(now=self.MONDAY_NOON)
        self.assertTrue(summary.daytime)
        self.assertEqual(summary.parallel_accounts, 1, "낮에는 묶음 하나씩")
        self.assertEqual(set(used), {(2, nightly_scan.DAY_TASK_SECONDS)})

    def test_full_power_keeps_the_night_profile(self):
        summary = self._run(now=self.MONDAY_NOON, full_power=True, parallel_accounts=3)
        self.assertFalse(summary.daytime)
        self.assertEqual(summary.parallel_accounts, 3)

    def test_daytime_pauses_while_the_server_is_busy(self):
        calls = {"n": 0}

        def verdict(watch):
            calls["n"] += 1
            level = loadwatch.LEVEL_BUSY if calls["n"] <= 3 else loadwatch.LEVEL_OK
            return loadwatch.Verdict(level, ["NFS 왕복 30.0ms (문턱 20ms)"])

        with patch.object(loadwatch.Watch, "verdict", verdict):
            summary = self._run(now=self.MONDAY_NOON)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertGreaterEqual(summary.day_pauses, 1)

    def test_the_daytime_cron_run_only_picks_up_what_tonight_left(self):
        # 밤(새벽 3시)에 a 만 끝냈다고 친다.
        with scan_store.session(self.data_dir) as conn:
            a = self.accounts[0].account_id
            scan_store.mark_generation_completed(
                conn, a, 1, completed_at=datetime(2026, 11, 30, 3, 0).astimezone(timezone.utc).isoformat())
        summary = self._run(now=self.MONDAY_NOON, triggered_by=nightly_scan.TRIGGER_DAYTIME)
        skipped = [o.account_name for o in summary.accounts
                   if o.baseline_status == nightly_scan.BASELINE_SKIPPED]
        self.assertEqual(skipped, ["a"], "오늘 아침에 끝낸 계정은 낮에 다시 재지 않는다")

    def test_nothing_left_today_means_no_run_at_all(self):
        """매시 뜨는 낮 줄 - 다 쟀으면 잠금·보고서를 건드리지 않고 물러난다."""

        with scan_store.session(self.data_dir) as conn:
            for account in self.accounts:
                scan_store.mark_generation_completed(
                    conn, account.account_id, 1,
                    completed_at=datetime(2026, 11, 30, 4, 0).astimezone(timezone.utc).isoformat())
        with patch.object(nightly_scan, "_generate_reports") as reports:
            summary = self._run(now=self.MONDAY_NOON, triggered_by=nightly_scan.TRIGGER_DAYTIME)
        self.assertFalse(summary.started)
        self.assertIn("다 쟀습니다", summary.reason)
        reports.assert_not_called()

    def test_the_daytime_cron_run_stays_out_of_the_night_and_can_be_turned_off(self):
        night = self._run(now=datetime(2026, 11, 30, 23, 0), triggered_by=nightly_scan.TRIGGER_DAYTIME)
        self.assertFalse(night.started)
        self.config.settings.daytime_scan = False
        off = self._run(now=self.MONDAY_NOON, triggered_by=nightly_scan.TRIGGER_DAYTIME)
        self.assertFalse(off.started)
        self.assertIn("daytime_scan", off.reason)


class NightDefaultsTests(unittest.TestCase):
    def test_nights_run_eight_volumes_in_their_own_processes(self):
        settings = config_module.Settings()
        self.assertEqual(settings.nightly_parallel_accounts, 8)
        self.assertEqual(settings.weekend_parallel_accounts, 8)
        self.assertTrue(settings.scan_in_processes)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
