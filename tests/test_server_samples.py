"""서버 부하 이력 - 저장, 조회, 보존, 그리고 두 수집 경로.

## 이것이 답하려는 질문

지금까지 남은 것은 "우리 스캔이 CPU 몇 %를 썼나"뿐이었다. 그것만으로는
판단이 안 된다:

- 그 시각에 서버에서 **다른 무엇이** 돌고 있었나.
- 스캔이 없는 **평소** 이 서버는 어떤 모습인가 (비교 대상).
- NFS 쪽으로는 얼마나 나갔고, 느렸다면 파일서버 탓인가 우리 슬롯 탓인가.

## 여기서 지키는 것

- 못 잰 표본을 저장하지 않는다. 빈 행이 쌓이면 "그 시각엔 한가했다"로 읽힌다.
- 재는 쪽이 실패해도 수집/스캔은 계속된다.
- 촘촘한 표본과 성긴 표본의 보존 기간이 서로를 깎지 않는다.
"""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import nfsstat, procstat, scan_store, servermon
from tests import support


def iso(days_ago=0, hours=0):
    moment = datetime.now(timezone.utc) - timedelta(days=days_ago, hours=hours)
    return moment.isoformat()


def process(pid=1, comm="virtuoso", user="alice", cpu=50.0, rss_kb=1000, ours=False):
    return procstat.ProcessLoad(
        pid=pid, comm=comm, cpu_percent=cpu, rss_kb=rss_kb, state="R",
        user=user, is_ours=ours, cmdline=f"/bin/{comm} --run",
    )


def mount(point="/mnt/a", ops=1000, rtt=2.0, queue=0.5):
    item = nfsstat.MountDelta(
        device="filer:/ifs/a", mount_point=point, nfs_version="3",
        seconds=10.0, total_ops=ops, ops_per_second=ops / 10.0,
        read_bytes=5_000_000, write_bytes=1000,
    )
    item.ops["GETATTR"] = nfsstat.OpDelta(
        name="GETATTR", ops=ops, avg_rtt_ms=rtt, avg_queue_ms=queue
    )
    return item


def sample(sampled_at=None, busy=40.0, ours_cpu=20.0, processes=(), mounts=()):
    return servermon.ServerSample(
        sampled_at=sampled_at or iso(),
        interval_seconds=10.0,
        cpu_count=32,
        cpu_busy_percent=busy,
        cpu_iowait_percent=5.0,
        load_avg_1m=3.0,
        procs_blocked=2,
        blocked_ours=1,
        blocked_others=1,
        memory_total_kb=1000,
        memory_available_kb=400,
        memory_used_percent=60.0,
        scan_cpu_percent=ours_cpu,
        scan_rss_kb=500,
        scan_process_count=2,
        processes=list(processes),
        mounts=list(mounts),
    )


class StoreBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.conn.close)


class SaveTests(StoreBase):
    def test_round_trip(self):
        scan_store.save_server_sample(self.conn, sample())
        rows = scan_store.server_samples(self.conn)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["cpu_busy_percent"], 40.0)
        self.assertEqual(rows[0]["source"], scan_store.SOURCE_COLLECTOR)

    def test_an_unmeasured_sample_is_not_stored(self):
        """빈 행이 쌓이면 나중에 '그 시각엔 한가했다'로 잘못 읽힌다."""

        blank = servermon.ServerSample(sampled_at=iso(), interval_seconds=1.0)
        self.assertIsNone(scan_store.save_server_sample(self.conn, blank))
        self.assertEqual(scan_store.server_samples(self.conn), [])

    def test_nothing_at_all_is_not_an_error(self):
        self.assertIsNone(scan_store.save_server_sample(self.conn, None))

    def test_processes_hang_off_the_sample(self):
        sample_id = scan_store.save_server_sample(
            self.conn, sample(processes=[process(1), process(2, comm="du", ours=True)])
        )
        rows = support.sample_processes(self.conn, sample_id)
        self.assertEqual([row["comm"] for row in rows], ["virtuoso", "du"])
        self.assertEqual(rows[1]["is_ours"], 1)

    def test_mount_traffic_is_stored_with_both_latencies(self):
        """왕복과 큐를 갈라 두지 않으면 처방이 정반대로 나온다."""

        sample_id = scan_store.save_server_sample(
            self.conn, sample(mounts=[mount(rtt=2.0, queue=8.0)])
        )
        row = support.sample_mounts(self.conn, sample_id)[0]
        self.assertAlmostEqual(row["avg_rtt_ms"], 2.0)
        self.assertAlmostEqual(row["avg_queue_ms"], 8.0)
        self.assertGreater(row["queue_share"], 0.7)
        self.assertEqual(row["getattr_ops"], 1000)

    def test_the_run_it_belonged_to_is_kept(self):
        scan_store.save_server_sample(
            self.conn, sample(), source=scan_store.SOURCE_SCAN, run_id="run-1"
        )
        rows = scan_store.server_samples(self.conn, run_id="run-1")
        self.assertEqual(len(rows), 1)


class RangeTests(StoreBase):
    def setUp(self):
        super().setUp()
        for days in (0, 2, 10):
            scan_store.save_server_sample(self.conn, sample(sampled_at=iso(days)))

    def test_a_window_selects_only_what_is_inside(self):
        rows = scan_store.server_samples(self.conn, since=iso(3))
        self.assertEqual(len(rows), 2)

    def test_results_come_back_in_time_order(self):
        rows = scan_store.server_samples(self.conn)
        stamps = [row["sampled_at"] for row in rows]
        self.assertEqual(stamps, sorted(stamps))

    def test_the_source_can_be_narrowed(self):
        scan_store.save_server_sample(
            self.conn, sample(), source=scan_store.SOURCE_SCAN, run_id="r"
        )
        rows = scan_store.server_samples(self.conn, source=scan_store.SOURCE_SCAN)
        self.assertEqual(len(rows), 1)


class BusiestTests(StoreBase):
    """이 시간대에 서버를 쓴 것이 무엇인가."""

    def setUp(self):
        super().setUp()
        scan_store.save_server_sample(self.conn, sample(processes=[
            process(1, comm="virtuoso", user="alice", cpu=200.0, rss_kb=100),
            process(2, comm="du", user="svc", cpu=20.0, rss_kb=50, ours=True),
        ]))
        scan_store.save_server_sample(self.conn, sample(processes=[
            # 같은 작업이 죽었다 살아나 pid 가 바뀌었다.
            process(9, comm="virtuoso", user="alice", cpu=100.0, rss_kb=90),
            process(3, comm="hog", user="bob", cpu=1.0, rss_kb=9_000_000),
        ]))

    def test_the_same_job_is_one_row_even_with_a_new_pid(self):
        """사람이 알고 싶은 것은 '누구의 무슨 작업'이지 번호가 아니다."""

        rows = scan_store.busiest_processes(self.conn)
        virtuoso = [row for row in rows if row["comm"] == "virtuoso"]
        self.assertEqual(len(virtuoso), 1)
        self.assertEqual(virtuoso[0]["samples"], 2)
        self.assertAlmostEqual(virtuoso[0]["cpu_peak"], 200.0)

    def test_sorted_by_cpu(self):
        rows = scan_store.busiest_processes(self.conn, by=scan_store.BUSIEST_BY_CPU)
        self.assertEqual(rows[0]["comm"], "virtuoso")

    def test_sorted_by_memory(self):
        """CPU 는 안 쓰면서 메모리만 물고 있는 것은 CPU 정렬에 영영 안 잡힌다."""

        rows = scan_store.busiest_processes(self.conn, by=scan_store.BUSIEST_BY_MEMORY)
        self.assertEqual(rows[0]["comm"], "hog")

    def test_ours_is_marked_so_the_load_can_be_attributed(self):
        rows = scan_store.busiest_processes(self.conn)
        ours = {row["comm"]: row["is_ours"] for row in rows}
        self.assertEqual(ours["du"], 1)
        self.assertEqual(ours["virtuoso"], 0)

    def test_a_window_outside_the_data_gives_nothing(self):
        self.assertEqual(scan_store.busiest_processes(self.conn, since=iso(-1)), [])


class MountActivityTests(StoreBase):
    def test_mounts_are_summed_and_ranked(self):
        scan_store.save_server_sample(self.conn, sample(mounts=[
            mount("/mnt/busy", ops=5000), mount("/mnt/quiet", ops=10),
        ]))
        scan_store.save_server_sample(self.conn, sample(mounts=[mount("/mnt/busy", ops=3000)]))
        rows = scan_store.mount_activity(self.conn)
        self.assertEqual(rows[0]["mount_point"], "/mnt/busy")
        self.assertEqual(rows[0]["total_ops"], 8000)
        self.assertEqual(rows[0]["samples"], 2)


class PruneTests(StoreBase):
    def test_old_samples_and_their_children_go_together(self):
        old = scan_store.save_server_sample(
            self.conn, sample(sampled_at=iso(100), processes=[process()])
        )
        scan_store.save_server_sample(self.conn, sample(processes=[process()]))
        scan_store.prune_server_samples(self.conn, retention_days=90)
        self.assertEqual(len(scan_store.server_samples(self.conn)), 1)
        # 자식을 남기면 어느 것이 고아인지 알 방법이 없어진다.
        self.assertEqual(support.sample_processes(self.conn, old), [])

    def test_the_two_kinds_do_not_prune_each_other(self):
        """촘촘한 쪽과 성긴 쪽은 값어치가 달라 보존 기간이 다르다."""

        scan_store.save_server_sample(self.conn, sample(sampled_at=iso(40)))
        scan_store.save_server_sample(
            self.conn, sample(sampled_at=iso(40)),
            source=scan_store.SOURCE_SCAN, run_id="r",
        )
        scan_store.prune_server_samples(
            self.conn, retention_days=30, source=scan_store.SOURCE_SCAN
        )
        left = scan_store.server_samples(self.conn)
        self.assertEqual([row["source"] for row in left], [scan_store.SOURCE_COLLECTOR])


class RecorderTests(unittest.TestCase):
    """스캔 중 표본 - 부하 숫자보다 뜸하게 '무엇이 돌았나'를 뜬다."""

    def recorder(self, interval=30.0, server_interval=120.0, monitor=None):
        from smvwp import loadstat

        return loadstat.Recorder(
            interval_seconds=interval,
            server_interval_seconds=server_interval,
            server_monitor=monitor,
        )

    class FakeMonitor:
        def __init__(self):
            self.primed = 0
            self.taken = 0

        def prime(self):
            self.primed += 1

        def sample(self):
            self.taken += 1
            return sample()

    def test_the_process_list_is_taken_less_often_than_the_numbers(self):
        """`/proc` 을 수백 번 읽는 일이라 30초마다 밤새 하면 재는 쪽이 부담이 된다."""

        monitor = self.FakeMonitor()
        recorder = self.recorder(interval=30.0, server_interval=120.0, monitor=monitor)
        for _ in range(8):
            recorder.tick_once()
        self.assertEqual(monitor.taken, 2)          # 4틱마다 한 번
        self.assertEqual(len(recorder.samples()), 8)

    def test_a_slow_interval_still_samples_every_tick(self):
        """주기가 이미 길면 더 띄엄띄엄 볼 이유가 없다."""

        monitor = self.FakeMonitor()
        recorder = self.recorder(interval=300.0, server_interval=120.0, monitor=monitor)
        recorder.tick_once()
        self.assertEqual(monitor.taken, 1)

    def test_the_baseline_primes_the_monitor(self):
        """기준점을 안 잡으면 첫 표본이 비고 스캔 초반이 시계열에서 사라진다."""

        monitor = self.FakeMonitor()
        recorder = self.recorder(monitor=monitor)
        recorder.baseline(warmup_seconds=0.0)
        self.assertEqual(monitor.primed, 1)

    def test_a_failing_monitor_does_not_stop_the_recording(self):
        """재는 쪽 때문에 스캔이 멈추면 본말이 뒤집힌다."""

        class Broken(self.FakeMonitor):
            def sample(self):
                raise OSError("boom")

        recorder = self.recorder(interval=30.0, server_interval=30.0, monitor=Broken())
        recorder.tick_once()
        self.assertEqual(len(recorder.samples()), 1)
        self.assertEqual(recorder.server_samples(), [])

    def test_without_a_monitor_nothing_extra_happens(self):
        recorder = self.recorder()
        recorder.tick_once()
        self.assertEqual(recorder.server_samples(), [])


class CollectorWiringTests(unittest.TestCase):
    """수집기가 도는 김에 한 벌 남기는가."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.data_dir.mkdir(parents=True)
        self.addCleanup(self.tmp.cleanup)

    def config(self):
        from smvwp import config as config_module

        return config_module.AppConfig(settings=config_module.Settings(), accounts=[])

    def run_cycle(self, take_one):
        from smvwp import cycle

        with patch.object(cycle.servermon, "take_one", side_effect=take_one), \
             patch.object(cycle.collector, "collect_all", return_value=[]), \
             patch.object(cycle.reports, "ensure_scheduled"), \
             patch.object(cycle.forecast_notify, "build_forecasts", return_value=[]), \
             patch.object(cycle.forecast_notify, "notify_forecasts"):
            cycle.run_collection_cycle(self.data_dir, self.config())

    def test_a_sample_lands_in_the_scan_database(self):
        self.run_cycle(lambda work, with_cmdline, **_kw: (work(), sample())[1])
        conn = scan_store.connect(self.data_dir)
        self.addCleanup(conn.close)
        rows = scan_store.server_samples(conn)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], scan_store.SOURCE_COLLECTOR)

    def test_the_df_work_still_runs_when_measuring_blows_up(self):
        """부가 정보 때문에 수집 자체가 실패로 끝나면 안 된다."""

        done = []

        def explode(work, with_cmdline, **_kw):
            raise OSError("no /proc")

        from smvwp import cycle

        with patch.object(cycle.servermon, "take_one", side_effect=explode), \
             patch.object(cycle.collector, "collect_all", side_effect=lambda *a, **k: done.append(1) or []), \
             patch.object(cycle.reports, "ensure_scheduled"), \
             patch.object(cycle.forecast_notify, "build_forecasts", return_value=[]), \
             patch.object(cycle.forecast_notify, "notify_forecasts"):
            cycle.run_collection_cycle(self.data_dir, self.config())
        self.assertEqual(done, [1])

    def outcome(self):
        from smvwp import cycle

        return cycle.read_timing(self.data_dir)["server_sample"]

    def test_what_happened_to_the_sample_is_kept_with_the_timing(self):
        """실기에서 표본이 한 번도 안 쌓였는데 로그에 아무 말이 없었다 - 잴 수 없음과
        빈 표본은 말없이 버려졌다. 이제 바퀴마다 결과 한 마디가 남는다 (diagnose 요약)."""

        self.run_cycle(lambda work, with_cmdline, **_kw: (work(), sample())[1])
        self.assertTrue(self.outcome().startswith("저장 (id "), self.outcome())

        with self.assertLogs("smvwp.cycle", "WARNING") as logs:
            self.run_cycle(lambda work, with_cmdline, **_kw: (work(), None)[1])
        self.assertIn("잴 수 없음", self.outcome())
        self.assertIn("서버 부하 표본", logs.output[0])

        empty = sample(busy=None)
        empty.load_avg_1m = None
        with self.assertLogs("smvwp.cycle", "WARNING"):
            self.run_cycle(lambda work, with_cmdline, **_kw: (work(), empty)[1])
        self.assertIn("빈 표본", self.outcome())

        def explode(work, with_cmdline, **_kw):
            raise OSError("no /proc")

        with self.assertLogs("smvwp.cycle", "ERROR"):
            self.run_cycle(explode)
        self.assertIn("측정 실패: OSError", self.outcome())

    def test_a_busy_scan_database_is_named(self):
        import sqlite3

        from smvwp import cycle

        with patch.object(cycle.scan_store, "save_server_sample",
                          side_effect=sqlite3.OperationalError("database is locked")), \
                self.assertLogs("smvwp.cycle", "WARNING"):
            self.run_cycle(lambda work, with_cmdline, **_kw: (work(), sample())[1])
        self.assertIn("스캔 DB 잠김", self.outcome())

    # -- 스캔 DB 가 잠겼을 때 -------------------------------------------------
    #
    # 실기 로그: '스캔 DB 가 잠겨 있어 이번 서버 부하 표본은 건너뜁니다' - 수집할 때마다
    # 남(스캔)이 쓰기 잠금을 30초 넘게 쥐고 있어 표본이 한 벌도 안 쌓였다. 표본은 잃지
    # 않고 미뤄 뒀다가 다음 수집 때 넣는다.
    def locked(self, after=0):
        """`after` 벌은 넣고 그다음에 잠긴다 - 넣다 만 것이 남지 않는지 보려고."""

        import sqlite3

        from smvwp import cycle

        real = cycle.scan_store.save_server_sample
        calls = []

        def save(*args, **kwargs):
            calls.append(1)
            if len(calls) > after:
                raise sqlite3.OperationalError("database is locked")
            return real(*args, **kwargs)

        return patch.object(cycle.scan_store, "save_server_sample", side_effect=save)

    def rows(self):
        conn = scan_store.connect(self.data_dir)
        try:
            return scan_store.server_samples(conn)
        finally:
            conn.close()

    def pending(self):
        from smvwp import cycle

        return cycle.read_pending_samples(self.data_dir)

    def stamped(self, hours_ago):
        return lambda work, with_cmdline, **_kw: (work(), sample(sampled_at=iso(hours=hours_ago)))[1]

    def test_a_locked_scan_database_keeps_the_sample_for_next_time(self):
        with self.locked(), self.assertLogs("smvwp.cycle", "WARNING") as logs:
            self.run_cycle(self.stamped(1))
        self.assertEqual(self.rows(), [])
        self.assertEqual(len(self.pending()), 1)
        self.assertIn("미뤄", self.outcome())
        self.assertIn("미뤄", logs.output[0])

        self.run_cycle(self.stamped(0))
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["source"] for row in rows], [scan_store.SOURCE_COLLECTOR] * 2)
        self.assertLess(rows[0]["sampled_at"], rows[1]["sampled_at"])
        self.assertEqual(self.pending(), [])
        self.assertTrue(self.outcome().startswith("저장 (id "), self.outcome())

    def test_the_processes_and_mounts_wait_with_the_sample(self):
        full = sample(processes=[process(7, "calibre", "bob", 80.0)], mounts=[mount()])
        with self.locked(), self.assertLogs("smvwp.cycle", "WARNING"):
            self.run_cycle(lambda work, with_cmdline, **_kw: (work(), full)[1])
        self.run_cycle(self.stamped(0))
        conn = scan_store.connect(self.data_dir)
        self.addCleanup(conn.close)
        jobs = scan_store.busiest_processes(conn)
        self.assertEqual([entry["comm"] for entry in jobs], ["calibre"])
        self.assertEqual(len(scan_store.mount_activity(conn)), 1)

    def test_a_lock_half_way_through_leaves_nothing_half_saved(self):
        """미뤄 둔 것을 넣다가 잠기면 넣은 것도 되돌린다 - 다음에 두 번 들어가지 않게."""

        with self.locked(), self.assertLogs("smvwp.cycle", "WARNING"):
            self.run_cycle(self.stamped(2))
        with self.locked(after=1), self.assertLogs("smvwp.cycle", "WARNING"):
            self.run_cycle(self.stamped(1))
        self.assertEqual(self.rows(), [])
        self.assertEqual(len(self.pending()), 2)

        self.run_cycle(self.stamped(0))
        self.assertEqual(len(self.rows()), 3)

    def test_a_lock_after_the_samples_went_in_does_not_put_them_aside_again(self):
        """넣고 커밋한 뒤 옛것 정리에서 잠기면 - 이미 들어간 것을 다시 미루면 두 번 들어간다."""

        import sqlite3

        from smvwp import cycle

        with self.locked(), self.assertLogs("smvwp.cycle", "WARNING"):
            self.run_cycle(self.stamped(2))
        with patch.object(cycle.scan_store, "prune_server_samples",
                          side_effect=sqlite3.OperationalError("database is locked")), \
                self.assertLogs("smvwp.cycle", "INFO") as logs:
            self.run_cycle(self.stamped(1))
        # 남이 쥐고 있었던 것은 고장이 아니다 - 경고로 세지 않는다 (2026-12-07 실기 `[SM W-WCJTJ]`).
        pruned = [record for record in logs.records if "옛 표본 정리" in record.getMessage()]
        self.assertEqual([record.levelname for record in pruned], ["INFO"])
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.pending(), [])
        self.assertTrue(self.outcome().startswith("저장 (id "), self.outcome())

        self.run_cycle(self.stamped(0))
        self.assertEqual(len(self.rows()), 3)

    def test_a_sample_already_in_is_not_put_in_twice(self):
        """넣고 나서 미뤄 둔 목록을 비우기 전에 죽었다 - 다음 수집이 같은 것을 또 넣지 않는다."""

        from smvwp import cycle

        with self.locked(), self.assertLogs("smvwp.cycle", "WARNING"):
            self.run_cycle(self.stamped(1))
        left = cycle.pending_path(self.data_dir).read_text(encoding="utf-8")
        self.run_cycle(self.stamped(0))
        cycle.pending_path(self.data_dir).write_text(left, encoding="utf-8")
        self.run_cycle(self.stamped(0.5))
        self.assertEqual(len(self.rows()), 3)

    def test_the_waiting_pile_is_capped(self):
        from smvwp import cycle

        with patch.object(cycle, "PENDING_LIMIT", 3), self.locked(),                 self.assertLogs("smvwp.cycle", "WARNING"):
            for hours in (5, 4, 3, 2, 1):
                self.run_cycle(self.stamped(hours))
        stamps = [item.sampled_at for item in self.pending()]
        self.assertEqual(len(stamps), 3)
        self.assertEqual(stamps, sorted(stamps))
        self.assertGreater(stamps[0], iso(hours=3.5))   # 가장 옛것 둘이 밀려났다

    def test_the_lock_warning_says_whether_a_scan_holds_it(self):
        """잠금을 누가 쥐었나 - 스캔이 돌고 있었는지가 다음 손을 가른다."""

        import json
        import os

        from smvwp import scan_lock

        scan_lock.lock_file(self.data_dir).write_text(json.dumps({
            "run_id": "day-1", "pid": os.getpid(), "triggered_by": "daytime",
            "started_at": iso(hours=1), "host": scan_lock.this_host(),
        }), encoding="utf-8")
        with self.locked(), self.assertLogs("smvwp.cycle", "WARNING") as logs:
            self.run_cycle(self.stamped(0))
        self.assertIn("daytime", self.outcome())
        self.assertIn("daytime", logs.output[0])

    def test_a_sample_survives_the_trip_through_a_file(self):
        from dataclasses import asdict

        full = sample(processes=[process(7, "calibre", "bob", 80.0)], mounts=[mount()])
        back = servermon.sample_from_dict(servermon.sample_to_dict(full))
        self.assertEqual(asdict(back), asdict(full))
        self.assertEqual(back.mounts[0].avg_rtt_ms, full.mounts[0].avg_rtt_ms)

    @unittest.skipUnless(procstat.available(), "/proc 이 있는 리눅스에서만 (CI)")
    def test_a_real_collection_on_linux_leaves_a_sample(self):
        """가짜 없이 이 장비의 /proc 으로 잰다 - 실기에서 표본이 한 번도 안 쌓였는데, 다른
        시험은 모두 재는 쪽(`take_one`)을 가짜로 바꿔 리눅스에서 실제로 재고 남기는 길은
        아무도 안 돌렸다."""

        from smvwp import cycle

        with patch.object(cycle.collector, "collect_all", return_value=[]), \
             patch.object(cycle.reports, "ensure_scheduled"), \
             patch.object(cycle.forecast_notify, "build_forecasts", return_value=[]), \
             patch.object(cycle.forecast_notify, "notify_forecasts"):
            cycle.run_collection_cycle(self.data_dir, self.config())
        self.assertTrue(self.outcome().startswith("저장 (id "), self.outcome())
        conn = scan_store.connect(self.data_dir)
        self.addCleanup(conn.close)
        rows = scan_store.server_samples(conn)
        self.assertEqual(len(rows), 1)
        self.assertIsNotNone(rows[0]["load_avg_1m"])

    def test_the_command_line_switch_is_honoured(self):
        """다른 사용자의 작업 내용이 그대로 남는 곳이라 끌 수 있어야 한다."""

        from smvwp import config as config_module, cycle

        seen = {}

        def remember(work, with_cmdline, **_kw):
            seen["cmdline"] = with_cmdline
            seen["accounts"] = _kw.get("account_paths")
            work()
            return None

        settings = config_module.Settings()
        settings.record_process_cmdline = False
        config = config_module.AppConfig(settings=settings, accounts=[
            config_module.Account(name="a", path="/proj/abc/u1"),
            config_module.Account(name="off", path="/home/bob", enabled=False)])
        with patch.object(cycle.servermon, "take_one", side_effect=remember), \
             patch.object(cycle.collector, "collect_all", return_value=[]), \
             patch.object(cycle.reports, "ensure_scheduled"), \
             patch.object(cycle.forecast_notify, "build_forecasts", return_value=[]), \
             patch.object(cycle.forecast_notify, "notify_forecasts"):
            cycle.run_collection_cycle(self.data_dir, config)
        self.assertFalse(seen["cmdline"])
        # NFS 마운트는 켠 계정이 올라탄 것만 남긴다 (2026-12-10 - 남의 automount 로 표가 불어 창이 48초)
        self.assertEqual(seen["accounts"], ["/proj/abc/u1"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
