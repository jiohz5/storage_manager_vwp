"""서버 부하 창이 빨리 뜬다 - 지난 날의 작업 · 마운트 요약은 날마다 묶어 둔 것에서.

2026-12-08 실기 "부하 세기 메뉴에서 너무 늦게 뜸, 로딩 시간이 한참". 창은 30일 동안의 표본에서
작업 표(전부 · 우리 것)와 마운트 표를 GROUP BY 로 냈다. 스캔 중에는 1분마다 상위 10개라
수십만 줄이고 NFS 위다. 이제 수집기가 지난 날을 하루 한 줄씩 묶고(`server_days.roll_days`),
창은 묶은 날은 묶음에서, 오늘 · 범위 첫날 · 안 묶은 날만 원래 표에서 읽는다 - 답은 같다.
"""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import scan_store
from smvwp.scan_store import server_days
from tests.test_server_samples import mount, process, sample

NOW = datetime(2026, 12, 8, 6, 30, tzinfo=timezone.utc)


def at(days_ago, hour):
    moment = NOW.replace(hour=hour, minute=0) - timedelta(days=days_ago)
    return moment.isoformat()


class _Days(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.conn.close)
        # 열흘 - 날마다 이른 시각과 늦은 시각, 우리 스캔 · 남의 작업 · 마운트 둘.
        for days_ago in range(10, -1, -1):
            for hour, source in ((1, scan_store.SOURCE_SCAN), (5, scan_store.SOURCE_COLLECTOR)):
                if days_ago == 0 and hour > NOW.hour:
                    continue
                busy = 10.0 + days_ago + hour
                scan_store.save_server_sample(self.conn, sample(
                    sampled_at=at(days_ago, hour),
                    processes=[
                        process(pid=1, comm="python3", user="jioh", cpu=100.0 + days_ago, ours=True),
                        process(pid=2, comm="du", user="jioh", cpu=30.0 + hour, rss_kb=20 + days_ago, ours=True),
                        process(pid=3, comm="matlab", user="alice", cpu=busy * 3, rss_kb=9000 - days_ago),
                        process(pid=4, comm="vcs", user=None, cpu=5.0 * hour, rss_kb=100 * days_ago),
                    ],
                    mounts=[mount("/mnt/a", ops=1000 + days_ago, rtt=1.0 + hour),
                            mount("/mnt/b", ops=50 * hour, rtt=0.5, queue=2.0)],
                ), source=source)

    def since(self, days):
        return (NOW - timedelta(days=days)).isoformat()

    def assertSameRows(self, new, old, key):
        self.assertEqual(len(new), len(old))
        old_by = {tuple(row[k] for k in key): dict(row) for row in old}
        for row in new:
            expected = old_by[tuple(row[k] for k in key)]
            for field, value in row.items():
                want = expected[field]
                if isinstance(value, float) or isinstance(want, float):
                    self.assertAlmostEqual(value, want, places=6, msg=field)
                else:
                    self.assertEqual(value, want, field)


class SameAnswerTests(_Days):
    def test_rolled_days_give_the_same_jobs_and_mounts(self):
        rolled = server_days.roll_days(self.conn, now=NOW)
        self.assertEqual(rolled, 10, "오늘 전의 열흘")
        for days in (3, 7, 30):
            since = self.since(days)
            for by in (scan_store.BUSIEST_BY_CPU, scan_store.BUSIEST_BY_MEMORY):
                everyone, ours = server_days.jobs(self.conn, since, by=by, limit=30, now=NOW)
                self.assertSameRows(everyone, scan_store.busiest_processes(
                    self.conn, since=since, by=by, limit=30), ("user_name", "comm", "is_ours"))
                self.assertSameRows(ours, scan_store.busiest_processes(
                    self.conn, since=since, by=by, limit=30, ours=True), ("user_name", "comm", "is_ours"))
                self.assertEqual([row["comm"] for row in everyone],
                                 [row["comm"] for row in scan_store.busiest_processes(
                                     self.conn, since=since, by=by, limit=30)])
            self.assertSameRows(server_days.mounts(self.conn, since, now=NOW),
                                scan_store.mount_activity(self.conn, since=since),
                                ("mount_point", "device"))

    def test_rolled_days_are_read_from_the_rollup_not_the_samples(self):
        server_days.roll_days(self.conn, now=NOW)
        since = self.since(7)
        before, _ours = server_days.jobs(self.conn, since, now=NOW)
        # 묶은 날의 프로세스 줄을 걷어내도 답이 같다 = 그날은 원래 표를 읽지 않는다.
        self.conn.execute(
            "DELETE FROM server_sample_processes WHERE sample_id IN "
            "(SELECT id FROM server_samples WHERE sampled_at >= ? AND sampled_at < ?)",
            ((NOW - timedelta(days=5)).date().isoformat(), NOW.date().isoformat()))
        self.conn.commit()
        after, _ours = server_days.jobs(self.conn, since, now=NOW)
        self.assertEqual(after, before)

    def test_days_not_rolled_yet_still_come_from_the_samples(self):
        since = self.since(7)
        everyone, _ours = server_days.jobs(self.conn, since, now=NOW)
        self.assertSameRows(everyone, scan_store.busiest_processes(self.conn, since=since, limit=20),
                            ("user_name", "comm", "is_ours"))


class RollTests(_Days):
    def test_rolling_again_does_nothing(self):
        self.assertEqual(server_days.roll_days(self.conn, now=NOW), 10)
        self.assertEqual(server_days.roll_days(self.conn, now=NOW), 0)

    def test_a_few_days_at_a_time(self):
        self.assertEqual(server_days.roll_days(self.conn, now=NOW, max_days=3), 3)
        self.assertEqual(server_days.roll_days(self.conn, now=NOW), 7)

    def test_a_late_sample_rolls_its_day_again(self):
        """잠겨 미뤄 뒀던 표본이 늦게 들어왔다 - 그날을 다시 묶는다."""

        server_days.roll_days(self.conn, now=NOW)
        scan_store.save_server_sample(self.conn, sample(
            sampled_at=at(2, 3), processes=[process(pid=9, comm="late", user="bob", cpu=999.0)]))
        self.assertEqual(server_days.roll_days(self.conn, now=NOW), 1)
        everyone, _ours = server_days.jobs(self.conn, self.since(5), now=NOW)
        self.assertEqual(everyone[0]["comm"], "late")

    def test_pruning_samples_prunes_their_days(self):
        server_days.roll_days(self.conn, now=NOW)
        with patch.object(scan_store.server, "datetime") as clock:
            clock.now.return_value = NOW
            scan_store.prune_server_samples(self.conn, 4, source=scan_store.SOURCE_SCAN)
        left = {row[0] for row in self.conn.execute(
            "SELECT DISTINCT day FROM server_daily_jobs WHERE source = ?", (scan_store.SOURCE_SCAN,))}
        self.assertTrue(left)
        self.assertGreaterEqual(min(left), (NOW - timedelta(days=4)).date().isoformat())
        kept = {row[0] for row in self.conn.execute(
            "SELECT DISTINCT day FROM server_daily_jobs WHERE source = ?", (scan_store.SOURCE_COLLECTOR,))}
        self.assertEqual(len(kept), 10, "다른 출처의 묶음은 그대로")


class WriteLockTests(_Days):
    def test_the_day_is_summed_before_the_write_lock_is_taken(self):
        """2026-12-09 실기 `[SM W-E1X23-VEJHJ E-J8MG2-DXHK6-5K8X5-OE]` - 지운 뒤 INSERT … SELECT GROUP BY
        로 묶어 하루치 표본을 읽는 내내 쓰기 잠금을 쥐었고, 그사이 남의 쓰기가 기다리다 터졌다."""

        seen = []
        self.conn.set_trace_callback(
            lambda sql: seen.append(self.conn.in_transaction) if "GROUP BY" in sql else None)
        self.addCleanup(self.conn.set_trace_callback, None)
        rolled = server_days.roll_days(self.conn, now=NOW)
        self.assertGreater(rolled, 0)
        self.assertEqual(len(seen), 2 * rolled)
        self.assertFalse(any(seen), "GROUP BY 가 쓰기 트랜잭션 안에서 돌았다")
        self.assertFalse(self.conn.in_transaction)


class AccountMountReadTests(unittest.TestCase):
    """2026-12-10 "nfs 전 계정 마운트를 체크할 필요가 있나 - 53초 중 48초가 마운트". 창은 계정이
    올라탄 마운트만 - 계정 경로의 조상과 계정 아래 마운트를 IN 으로 골라 기본 키로 찾는다."""

    POINTS = ("/proj", "/proj/abc", "/proj/abc/u1/sub", "/home/bob", "/home/carol")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.conn = scan_store.connect(Path(tmp.name) / "data")
        self.addCleanup(self.conn.close)
        for days_ago in range(4, -1, -1):
            scan_store.save_server_sample(self.conn, sample(
                sampled_at=at(days_ago, 2),
                mounts=[mount(point, ops=100 * (index + 1) + days_ago) for index, point in enumerate(self.POINTS)],
            ), source=scan_store.SOURCE_COLLECTOR)
        server_days.roll_days(self.conn, now=NOW, max_days=2)   # 둘은 묶음, 나머지는 원래 표

    def test_only_the_mounts_the_accounts_sit_on_with_the_same_numbers(self):
        since = (NOW - timedelta(days=10)).isoformat()
        everyone = {row["mount_point"]: row for row in server_days.mounts(self.conn, since, now=NOW)}
        ours = server_days.mounts(self.conn, since, now=NOW, accounts=["/proj/abc/u1"],
                                  nested=["/proj/abc/u1/sub"])
        self.assertEqual({row["mount_point"] for row in ours}, {"/proj/abc", "/proj/abc/u1/sub"})
        for row in ours:
            self.assertEqual(row, everyone[row["mount_point"]])
        self.assertEqual(server_days.mounts(self.conn, since, now=NOW, accounts=[]), [])

    def test_the_raw_samples_are_found_by_key_not_scanned(self):
        statements = []
        self.conn.set_trace_callback(statements.append)
        server_days.mounts(self.conn, (NOW - timedelta(days=10)).isoformat(), now=NOW,
                           accounts=["/proj/abc/u1"])
        self.conn.set_trace_callback(None)
        raw = next(text for text in statements if "FROM server_samples s JOIN server_sample_mounts" in text)
        plan = " ".join(str(tuple(row)) for row in self.conn.execute("EXPLAIN QUERY PLAN " + raw))
        self.assertIn("mount_point=?", plan, plan)


class WiringTests(_Days):
    def test_the_load_window_reads_the_rollup_once_not_every_sample_twice(self):
        from smvwp.gui import load_dialog
        from tests.test_gui_smoke import _app

        _app()
        reader = load_dialog._LoadReader(self.data_dir)
        slow = AssertionError("30일치 표본을 GROUP BY 로 훑었다")
        with patch.object(scan_store, "busiest_processes", side_effect=slow), \
                patch.object(scan_store, "mount_activity", side_effect=slow), \
                patch.object(server_days, "jobs", wraps=server_days.jobs) as jobs:
            payload = reader._work(30, scan_store.BUSIEST_BY_CPU)
        self.assertEqual(jobs.call_count, 1, "전부 · 우리 것을 한 번에")
        self.assertIn("matlab", [row["comm"] for row in payload["jobs"]])
        self.assertEqual({row["comm"] for row in payload["jobs_ours"]}, {"python3", "du"})
        self.assertEqual([row["mount_point"] for row in payload["mounts"]], ["/mnt/a", "/mnt/b"])

    def test_the_load_window_shows_only_the_enabled_accounts_mounts(self):
        from smvwp.gui import load_dialog
        from tests.test_gui_smoke import _app

        _app()
        reader = load_dialog._LoadReader(self.data_dir, account_paths=["/mnt/a/u1"])
        payload = reader._work(30, scan_store.BUSIEST_BY_CPU)
        self.assertEqual([row["mount_point"] for row in payload["mounts"]], ["/mnt/a"])

    def test_the_window_passes_its_enabled_accounts(self):
        from smvwp import config as config_module
        from smvwp.gui import load_dialog
        from tests.test_gui_smoke import _app

        _app()
        config = config_module.AppConfig(settings=config_module.Settings(), accounts=[
            config_module.Account(name="a", path="/mnt/a/u1"),
            config_module.Account(name="off", path="/mnt/b/u2", enabled=False)])
        with patch("smvwp.gui.load_dialog.LoadDialog._reload"), patch("smvwp.gui.now_strip.NowReader.start"):
            dialog = load_dialog.LoadDialog(self.data_dir, config)
        self.addCleanup(dialog.close)
        self.addCleanup(dialog._now_timer.stop)
        self.assertEqual(dialog._reader._account_paths, ["/mnt/a/u1"])

    def test_a_slow_read_says_which_part_was_slow(self):
        from smvwp.gui import load_dialog
        from tests.test_gui_smoke import _app

        _app()
        reader = load_dialog._LoadReader(self.data_dir)
        ticks = iter([0.0, 1.0, 9.0, 9.5])
        with patch.object(load_dialog.time, "monotonic", side_effect=lambda: next(ticks)), \
                self.assertLogs("smvwp.gui.load_dialog", level="WARNING") as logs:
            reader._work(30, scan_store.BUSIEST_BY_CPU)
        self.assertIn("작업 8.0초", logs.output[0])

    def test_the_collector_rolls_a_few_days_each_time(self):
        from smvwp import cycle

        with patch.object(server_days, "roll_days", return_value=3) as roll:
            cycle._roll_server_days(self.conn)
        self.assertEqual(roll.call_args.kwargs["max_days"], cycle.ROLL_DAYS_PER_CYCLE)

    def test_a_locked_database_only_waits_for_the_next_collection(self):
        import sqlite3

        from smvwp import cycle

        with patch.object(server_days, "roll_days",
                          side_effect=sqlite3.OperationalError("database is locked")), \
                self.assertLogs("smvwp.cycle", level="INFO") as logs:
            cycle._roll_server_days(self.conn)
        self.assertTrue(all(line.startswith("INFO") for line in logs.output))

    def test_a_collection_rolls_the_days(self):
        from tests.test_server_samples import CollectorWiringTests

        case = CollectorWiringTests("test_a_sample_lands_in_the_scan_database")
        case.data_dir = self.data_dir
        with patch("smvwp.cycle._roll_server_days") as roll:
            case.run_cycle(lambda work, with_cmdline, **_kw: (work(), sample())[1])
        self.assertEqual(roll.call_count, 1)

    def test_prepare_rolls_every_day_left(self):
        import io
        import types
        from contextlib import redirect_stdout

        import smvwp_cli
        from smvwp import config as config_module

        config_module.save_config(self.data_dir, config_module.load_config(self.data_dir))
        out = io.StringIO()
        with redirect_stdout(out), patch.object(server_days, "datetime") as clock:
            clock.now.return_value = NOW
            smvwp_cli.command_prepare(types.SimpleNamespace(data_dir=str(self.data_dir)))
        self.assertIn("서버 부하 날마다 묶기", out.getvalue())
        self.assertIn("10일", out.getvalue())


if __name__ == "__main__":
    unittest.main()
