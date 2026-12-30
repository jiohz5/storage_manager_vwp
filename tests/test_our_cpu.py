"""'우리 스캔 CPU' 는 스캔이 쓴 것만 - 15분 수집기가 제 몫을 스캔이라 적지 않는다.

2026-12-30 사용자 "우리 스캔 CPU 가 0.4 0.5 이러거든 새벽에, 낮도 최대가 2퍼대야 ... 부하가 너무 느슨한가?"
그 0.4% 는 스캔이 아니었다 (스캔은 01:24 에 끝났다). 수집기는 15분마다 제 프로세스 그룹을 '우리 스캔' 으로 셌다:

- 스캔이 안 돈 시간도 늘 '스캔 중' 이라, 부하 창의 '스캔 없을 때' 와 '가장 한가한 때' 는 실기에서 한 번도 안 나왔다.
- 스캔이 도는 동안 뜬 수집기의 표본은 그 스캔의 CPU 를 남의 작업으로 셌다.

이제 수집기는 스캔 잠금을 보고 그 스캔의 프로세스를 함께 센다. 잠금이 없으면 '스캔 없음' 이다."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import loadreport, procstat, scan_lock, scan_store, servermon
from smvwp.scan_store import server_days
from tests.test_server_samples import sample
from tests.test_servermon import counters, proc

KST = timezone(timedelta(hours=9))
TICKS = procstat.CLOCK_TICKS


def lock(data_dir, pid=4321, host=None, run_id="night-1"):
    data_dir.mkdir(parents=True, exist_ok=True)
    scan_lock.lock_file(data_dir).write_text(json.dumps({
        "run_id": run_id, "pid": pid, "triggered_by": "cron", "started_at": "2026-12-29T13:00:00+00:00",
        "host": scan_lock.this_host() if host is None else host}), encoding="utf-8")


class _Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"


class RunningHereTests(_Folder):
    """이 장비에서 지금 도는 스캔 - 수집기가 묻는 것."""

    def ask(self, alive=True):
        with patch.object(scan_lock, "_pid_alive", return_value=alive):
            return scan_lock.running_here(self.data_dir)

    def test_a_scan_on_this_machine_is_seen(self):
        lock(self.data_dir)
        self.assertEqual(self.ask().run_id, "night-1")

    def test_nothing_runs_without_a_lock(self):
        self.assertIsNone(self.ask())

    def test_a_dead_holder_is_not_a_scan(self):
        lock(self.data_dir)
        self.assertIsNone(self.ask(alive=False))

    def test_a_scan_on_another_machine_is_not_our_cpu(self):
        lock(self.data_dir, host="somewhere-else")
        self.assertIsNone(self.ask())


class CollectorSampleTests(unittest.TestCase):
    """수집기가 뜨는 한 벌 (pid 10 이 수집기, 20 · 21 이 스캔, 30 은 남)."""

    def take(self, info, groups):
        before = {pid: proc(pid, 0) for pid in (10, 20, 21, 30)}
        after = {10: proc(10, TICKS // 10), 20: proc(20, TICKS * 10), 21: proc(21, TICKS * 20, state="D"),
                 30: proc(30, TICKS * 5, state="D")}
        monitor = servermon.ServerMonitor(with_nfs=False, scan=lambda: info)
        with patch.object(procstat, "read_system_counters", side_effect=[counters(0, 0), counters(1000, 100)]), \
                patch.object(procstat, "read_memory", return_value=procstat.Memory()), \
                patch.object(procstat, "read_loadavg", return_value=procstat.LoadAverage()), \
                patch.object(procstat, "snapshot", side_effect=[before, after]), \
                patch.object(procstat, "our_pids", return_value=[10]), \
                patch.object(procstat, "group_pids", side_effect=lambda pid: groups.get(pid, [])), \
                patch.object(procstat, "enrich"), \
                patch.object(servermon.time, "monotonic", side_effect=[0.0, 10.0]):
            monitor.prime()
            return monitor.sample()

    def info(self, pid=20):
        return scan_lock.LockInfo(run_id="night-1", pid=pid, triggered_by="cron", started_at="x")

    def test_the_collector_alone_is_not_a_scan(self):
        got = self.take(None, {})
        self.assertEqual(got.scan_process_count, 0)
        self.assertIsNone(got.run_id)
        # 그래도 우리 도구가 쓴 것이다 - 남의 몫에서는 뺀다
        self.assertAlmostEqual(got.scan_cpu_percent, 1.0)
        self.assertEqual([item.pid for item in got.processes if item.is_ours], [10])

    def test_a_scan_running_beside_it_is_counted_as_ours(self):
        got = self.take(self.info(), {20: [20, 21]})
        self.assertEqual(got.run_id, "night-1")
        self.assertEqual(got.scan_process_count, 2)
        self.assertAlmostEqual(got.scan_cpu_percent, 301.0)      # 스캔 300 + 수집기 1
        self.assertAlmostEqual(got.others_cpu_percent, 90.0 - 301.0 / 4)
        self.assertEqual((got.blocked_ours, got.blocked_others), (1, 1))

    def test_a_scan_that_just_ended_is_no_scan(self):
        got = self.take(self.info(), {})
        self.assertIsNone(got.run_id)
        self.assertEqual(got.scan_process_count, 0)

    def test_the_sample_a_scan_takes_of_itself_is_as_before(self):
        """스캔이 스스로 뜨는 표본은 제 그룹이 곧 스캔이다 (`scan` 을 안 준다)."""

        monitor = servermon.ServerMonitor(with_nfs=False)
        with patch.object(procstat, "read_system_counters", side_effect=[counters(0, 0), counters(1000, 100)]), \
                patch.object(procstat, "read_memory", return_value=procstat.Memory()), \
                patch.object(procstat, "read_loadavg", return_value=procstat.LoadAverage()), \
                patch.object(procstat, "snapshot", side_effect=[{20: proc(20, 0)}, {20: proc(20, TICKS * 10)}]), \
                patch.object(procstat, "our_pids", return_value=[20]), \
                patch.object(procstat, "enrich"), \
                patch.object(servermon.time, "monotonic", side_effect=[0.0, 10.0]):
            monitor.prime()
            got = monitor.sample()
        self.assertEqual(got.scan_process_count, 1)
        self.assertAlmostEqual(got.scan_cpu_percent, 100.0)

    def test_a_failing_look_at_the_lock_does_not_lose_the_sample(self):
        def broken():
            raise OSError("NFS")

        monitor = servermon.ServerMonitor(with_nfs=False, scan=broken)
        with patch.object(procstat, "read_system_counters", side_effect=[counters(0, 0), counters(1000, 100)]), \
                patch.object(procstat, "read_memory", return_value=procstat.Memory()), \
                patch.object(procstat, "read_loadavg", return_value=procstat.LoadAverage()), \
                patch.object(procstat, "snapshot", side_effect=[{10: proc(10, 0)}, {10: proc(10, TICKS)}]), \
                patch.object(procstat, "our_pids", return_value=[10]), \
                patch.object(procstat, "enrich"), \
                patch.object(servermon.time, "monotonic", side_effect=[0.0, 10.0]):
            monitor.prime()
            got = monitor.sample()
        self.assertEqual(got.scan_process_count, 0)
        self.assertAlmostEqual(got.cpu_busy_percent, 90.0)

    @unittest.skipUnless(procstat.available(), "/proc 이 있는 리눅스에서만 (CI)")
    def test_the_processes_of_a_group_on_linux(self):
        import subprocess
        import sys

        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertEqual(procstat.group_pids(child.pid), [child.pid])
        self.assertNotIn(child.pid, procstat.our_pids())
        self.assertEqual(procstat.group_pids(2 ** 22 + 1), [])


class WiringTests(_Folder):
    def test_the_collector_hands_over_the_lock_and_keeps_the_run(self):
        from smvwp import config as config_module, cycle

        lock(self.data_dir)
        seen = {}

        def take_one(work, with_cmdline, scan=None, **_kw):
            work()
            seen["scan"] = scan()
            got = sample()
            got.run_id = seen["scan"].run_id
            return got

        config = config_module.AppConfig(settings=config_module.Settings(), accounts=[])
        with patch.object(cycle.servermon, "take_one", side_effect=take_one), \
                patch.object(scan_lock, "_pid_alive", return_value=True), \
                patch.object(cycle.collector, "collect_all", return_value=[]), \
                patch.object(cycle.reports, "ensure_scheduled"), \
                patch.object(cycle.forecast_notify, "build_forecasts", return_value=[]), \
                patch.object(cycle.forecast_notify, "notify_forecasts"):
            cycle.run_collection_cycle(self.data_dir, config)
        self.assertEqual(seen["scan"].run_id, "night-1")
        with scan_store.session(self.data_dir) as conn:
            rows = scan_store.server_samples(conn)
        self.assertEqual([(row["source"], row["run_id"]) for row in rows],
                         [(scan_store.SOURCE_COLLECTOR, "night-1")])

    def test_take_one_passes_it_on(self):
        made = []
        real = servermon.ServerMonitor
        ask = lambda: None  # noqa: E731

        def monitor(**kwargs):
            made.append(kwargs)
            return real(**kwargs)

        with patch.object(servermon, "ServerMonitor", side_effect=monitor), \
                patch.object(procstat, "available", return_value=False):
            servermon.take_one(scan=ask)
        self.assertIs(made[0]["scan"], ask)

    def test_a_sample_put_aside_remembers_its_run(self):
        item = sample()
        item.run_id = "night-1"
        self.assertEqual(servermon.sample_from_dict(servermon.sample_to_dict(item)).run_id, "night-1")


def night(conn, old=True):
    """22시(KST)에 시작해 01:24 에 끝난 스캔의 하룻밤 - 스캔은 1분마다, 수집기는 15분마다.

    `old` 면 판 .30.1 까지의 수집기 - 늘 제 프로세스 하나를 '우리 스캔' 으로 세고, 스캔 중이면 스캔의 CPU 를 남의 것으로."""

    start = datetime(2026, 12, 29, 22, 0, tzinfo=KST)
    end = datetime(2026, 12, 30, 1, 24, tzinfo=KST)
    moment = start
    while moment < end:
        item = sample(sampled_at=moment.astimezone(timezone.utc).isoformat(), busy=38.0, ours_cpu=960.0)
        item.scan_process_count, item.interval_seconds = 8, 60.0
        scan_store.save_server_sample(conn, item, source=scan_store.SOURCE_SCAN, run_id="night-1", commit=False)
        moment += timedelta(minutes=1)
    moment = datetime(2026, 12, 29, 12, 0, 20, tzinfo=KST)
    while moment < datetime(2026, 12, 30, 6, 0, tzinfo=KST):
        during = start <= moment < end
        item = sample(sampled_at=moment.astimezone(timezone.utc).isoformat(), busy=38.4 if during else 8.4,
                      ours_cpu=12.8 if old or not during else 972.8)
        item.scan_process_count = 1 if old else (8 if during else 0)
        scan_store.save_server_sample(conn, item, source=scan_store.SOURCE_COLLECTOR,
                                      run_id="night-1" if during and not old else None, commit=False)
        moment += timedelta(minutes=15)
    conn.commit()


class OldRowsTests(_Folder):
    """이미 쌓인 표본 - 옛 수집기가 '스캔 중' 이라 적은 것."""

    def setUp(self):
        super().setUp()
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)
        self.since = datetime(2026, 12, 29, 0, 0, tzinfo=timezone.utc).isoformat()

    def profile(self):
        return server_days.profile(self.conn, self.since, now=self.now, tz=KST)

    def check(self, profile):
        hours = {bucket.label: bucket for bucket in profile.hours}
        dawn = hours["04시"]
        self.assertTrue(dawn.scan_free, "스캔이 01:24 에 끝났는데 04시가 '스캔 중' 이다")
        self.assertIsNone(dawn.ours_cpu.average)
        self.assertAlmostEqual(dawn.others_cpu.average, 8.0)
        # 스캔이 돌던 23시 - 스캔이 뜬 표본대로
        self.assertAlmostEqual(hours["23시"].ours_cpu.average, 30.0, places=1)
        self.assertAlmostEqual(hours["23시"].others_cpu.average, 8.0, places=1)
        # '스캔 없을 때' 가 있다 - 비교할 것이 생긴다
        self.assertAlmostEqual(profile.split["without_scan"].others_cpu.average, 8.0)
        self.assertAlmostEqual(profile.split["with_scan"].ours_cpu.average, 30.0, places=1)
        self.assertTrue(loadreport.quietest_hours(profile.hours))

    def test_old_collector_rows_are_read_as_no_scan(self):
        night(self.conn)
        self.check(self.profile())

    def test_new_collector_rows_say_it_themselves(self):
        night(self.conn, old=False)
        self.check(self.profile())

    def test_the_same_answer_from_the_rows_themselves(self):
        night(self.conn)
        rows = scan_store.server_samples(self.conn, since=self.since, limit=10 ** 6)
        split = loadreport.split_by_scan(rows)
        self.assertEqual(split["without_scan"].samples, self.profile().split["without_scan"].samples)
        self.assertEqual(split["with_scan"].samples, self.profile().split["with_scan"].samples)

    def test_days_rolled_under_the_old_rule_are_rolled_again(self):
        night(self.conn)
        server_days.roll_days(self.conn, now=self.now)
        # 옛 판이 묶은 꼴 - 규칙 표시가 없고, 수집기의 줄이 모두 '스캔 중'
        self.conn.execute("UPDATE server_daily_hours SET rule = NULL")
        self.conn.execute("UPDATE server_daily_hours SET scanning = 1 WHERE source = 'collector'")
        self.conn.commit()
        self.check(self.profile())                       # 다시 묶기 전에는 원래 표에서
        self.assertEqual(server_days.roll_days(self.conn, now=self.now), 1)     # UTC 로는 하루 (03~21시)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM server_daily_hours WHERE source = 'collector' AND scanning = 1").fetchone()[0], 0)
        self.check(self.profile())
        self.assertEqual(server_days.roll_days(self.conn, now=self.now), 0)

    def old_night(self, cpu: float) -> dict:
        """스캔의 표본은 30일 뒤 지워진다 - 옛 수집기의 줄만 남은 밤 (22:00 ~ 01:24 의 실행이 평균 `cpu` % 를 썼다)."""

        night(self.conn)
        self.conn.execute("DELETE FROM server_samples WHERE source = ?", (scan_store.SOURCE_SCAN,))
        self.conn.execute(
            "INSERT INTO scan_runs (run_id, triggered_by, started_at, ended_at, status, cpu_system_percent_avg) "
            "VALUES ('night-1', 'cron', ?, ?, 'completed', ?)",
            (datetime(2026, 12, 29, 22, 0, tzinfo=KST).astimezone(timezone.utc).isoformat(),
             datetime(2026, 12, 30, 1, 24, tzinfo=KST).astimezone(timezone.utc).isoformat(), cpu))
        self.conn.commit()
        return {bucket.label: bucket for bucket in self.profile().hours}

    def test_our_scan_is_not_painted_as_other_jobs_once_its_own_samples_are_gone(self):
        """90일 보기의 31일째부터 - 옛 수집기는 스캔의 30% 를 남의 것으로 적었다. 누구 것인지 모르는 줄은 뺀다."""

        hours = self.old_night(cpu=30.0)
        self.assertNotIn("23시", hours)
        self.assertAlmostEqual(hours["04시"].others_cpu.average, 8.0)
        self.assertAlmostEqual(hours["21시"].others_cpu.average, 8.0)
        server_days.roll_days(self.conn, now=self.now)          # 묶은 것도 같다
        self.assertNotIn("23시", {bucket.label for bucket in self.profile().hours})

    def test_a_light_scan_does_not_empty_the_day(self):
        """낮의 가벼운 스캔이 온종일 돌았다고 일과 시간의 '다른 작업' 을 버리지 않는다."""

        self.assertIn("23시", self.old_night(cpu=1.0))

    def test_an_old_database_gets_the_new_columns(self):
        self.conn.execute("DROP TABLE server_daily_hours")
        columns = ", ".join(f"{name} REAL" for name in server_days._hour_fields())
        self.conn.execute("CREATE TABLE server_daily_hours (day TEXT, hour INTEGER, source TEXT, scanning INTEGER, "
                          "samples INTEGER, " + columns + ")")
        self.conn.commit()
        scan_store.db._initialize(self.conn)
        names = {row[1] for row in self.conn.execute("PRAGMA table_info(server_daily_hours)")}
        self.assertLessEqual({"rule", "scan_seconds"}, names)


class RuleTests(unittest.TestCase):
    def test_a_collector_row_needs_a_run_to_be_a_scan(self):
        row = {"source": "collector", "scan_process_count": 1, "run_id": None}
        self.assertFalse(loadreport.scan_was_running(row))
        self.assertTrue(loadreport.scan_was_running(dict(row, run_id="night-1")))
        self.assertTrue(loadreport.scan_was_running(dict(row, source="scan")))

    def test_the_two_names_are_the_same(self):
        self.assertEqual(loadreport.COLLECTOR, scan_store.SOURCE_COLLECTOR)
        self.assertEqual(loadreport.SCAN, scan_store.SOURCE_SCAN)

    def test_a_row_near_no_scan_stays(self):
        rows = [{"source": "collector", "scan_process_count": 1, "run_id": None,
                 "sampled_at": "2026-12-29T18:00:00+00:00"},
                {"source": "scan", "scan_process_count": 8, "run_id": "n", "sampled_at": "2026-12-29T18:10:00+00:00"}]
        self.assertEqual(loadreport.usable(rows), rows)
        near = dict(rows[0], sampled_at="2026-12-29T18:09:00+00:00")
        self.assertEqual(loadreport.usable([near, rows[1]]), [rows[1]])


class RunShareTests(unittest.TestCase):
    """실행 요약의 '스캔 CPU' - 갈래가 프로세스면 부모에게는 끝난 갈래만 보였다."""

    @unittest.skipUnless(procstat.available(), "/proc 이 있는 리눅스에서만 (CI)")
    def test_a_child_still_running_is_in_the_share(self):
        import subprocess
        import sys
        import time

        from smvwp import loadstat

        load = loadstat.Accumulator(group=True)
        load.sample()
        child = subprocess.Popen([sys.executable, "-c", "while True: pass"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        time.sleep(1.5)
        busy = load.sample()
        self.assertGreater(busy, 40.0, "도는 자식의 CPU 가 안 잡힌다")
        child.kill()
        child.wait()
        time.sleep(0.5)
        after = load.sample()
        # 거둔 순간 자식이 평생 쓴 CPU 가 한꺼번에 들어오지 않는다
        self.assertLess(after, 60.0)

    def test_the_group_counts_the_living_and_what_they_reaped(self):
        from smvwp import loadstat

        stats = {10: (100, 50), 20: (30, 0)}
        with patch.object(procstat, "our_pids", return_value=[10, 20]), \
                patch.object(loadstat, "_jiffies_of", side_effect=lambda pid: sum(stats[pid])):
            self.assertEqual(loadstat._group_jiffies(), 180)

    def shares(self, *group):
        """그룹의 합이 차례로 이렇게 읽힐 때 구간마다의 몫 (장비 전체는 구간마다 1000)."""

        from smvwp import loadstat

        with patch.object(loadstat, "_group_jiffies", side_effect=list(group)), \
                patch.object(loadstat, "_system_jiffies", side_effect=range(10_000, 99_000, 1000)):
            sampler = loadstat.Sampler(group=True)
            return [sampler.take().system_percent for _ in group[1:]]

    def test_a_lane_ending_while_we_read(self):
        """갈래가 끝나는 순간에 읽으면 그 갈래가 한 번 빠지거나 (부모를 먼저 읽음) 두 번 세어진다 (갈래를 먼저 읽음).

        그 값을 기준으로 삼으면 다음 구간에 갈래가 평생 쓴 CPU 가 한꺼번에 들어온다 - 기준을 두고 다음에 다시 견준다."""

        self.assertEqual(self.shares(1000, 400, 1100), [None, 5.0])
        self.assertEqual(self.shares(1000, 500_000, 1100), [None, 5.0])

    def test_a_lane_reaped_by_someone_else(self):
        """거두는 이가 그룹 밖이면 (부모를 잃은 갈래) 합이 준 채로 남는다 - 거기서 다시 잰다. 음수 몫은 없다."""

        self.assertEqual(self.shares(1000, 400, 450, 550), [None, None, 10.0])


if __name__ == "__main__":
    unittest.main()
