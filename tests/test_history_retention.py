"""알림 감사 기록(`notify_audit/`)과 상세 스캔 실행 기록(`scan_runs`)은 1년만 남긴다.

예전에는 둘 다 지우는 코드가 없어 끝없이 쌓였다 - 데이터 폴더 화면도 '지우지 않음' 이라
적었다. 1년으로 정했다 (2026-12-06 사용자 결정, `history_retention_days`)."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import cycle, data_inventory, notifications, scan_store, servermon

NOW = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)


def audit_name(moment: datetime, account_id: str = "acct") -> str:
    """`notifications._event_filename` 과 같은 꼴 - 앞 10글자가 날짜다."""

    safe = moment.isoformat().replace(":", "").replace("+", "_")
    return f"{safe}_{account_id}_warn_0123abcd.json"


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()

    def add_run(self, conn, run_id, started):
        scan_store.start_run(conn, run_id, "cron")
        conn.execute("UPDATE scan_runs SET started_at = ? WHERE run_id = ?",
                     (started.isoformat(), run_id))
        conn.commit()

    def run_ids(self, conn):
        return sorted(row["run_id"] for row in conn.execute("SELECT run_id FROM scan_runs"))

    def write_audit_file(self, moment, account_id="acct"):
        folder = notifications.audit_dir(self.data_dir)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / audit_name(moment, account_id)
        path.write_text("{}", encoding="utf-8")
        return path


class DefaultTests(unittest.TestCase):
    def test_one_year_by_default_and_checked_like_other_numbers(self):
        self.assertEqual(config_module.Settings().history_retention_days, 365)
        names = [entry[0] for entry in config_module._NUMBER_RANGES]
        self.assertIn("history_retention_days", names)


class PruneRunsTests(_Case):
    def test_runs_older_than_the_window_go_and_newer_ones_stay(self):
        with scan_store.session(self.data_dir) as conn:
            self.add_run(conn, "old", NOW - timedelta(days=400))
            self.add_run(conn, "edge", NOW - timedelta(days=364))
            self.add_run(conn, "new", NOW - timedelta(days=3))
            removed = scan_store.prune_runs(conn, 365, now=NOW)
            self.assertEqual(removed, 1)
            self.assertEqual(self.run_ids(conn), ["edge", "new"])

    def test_the_latest_run_stays_even_when_it_is_older_than_the_window(self):
        """스캔이 1년 넘게 안 돌았어도 '마지막 실행' 은 상태 화면과 진단이 읽는다."""

        with scan_store.session(self.data_dir) as conn:
            self.add_run(conn, "older", NOW - timedelta(days=800))
            self.add_run(conn, "last", NOW - timedelta(days=500))
            removed = scan_store.prune_runs(conn, 365, now=NOW)
            self.assertEqual(removed, 1)
            self.assertEqual(self.run_ids(conn), ["last"])
            self.assertEqual(scan_store.latest_run(conn)["run_id"], "last")


class PruneAuditTests(_Case):
    def test_only_files_dated_before_the_window_go(self):
        old = self.write_audit_file(NOW - timedelta(days=400))
        edge = self.write_audit_file(NOW - timedelta(days=364))
        new = self.write_audit_file(NOW - timedelta(days=1))

        removed = notifications.prune_old_audit(self.data_dir, 365, now=NOW)

        self.assertEqual(removed, 1)
        self.assertFalse(old.exists())
        self.assertTrue(edge.exists())
        self.assertTrue(new.exists())

    def test_files_named_otherwise_are_left_alone(self):
        """이 도구가 쓴 꼴(날짜로 시작하는 .json)이 아니면 건드리지 않는다."""

        folder = notifications.audit_dir(self.data_dir)
        folder.mkdir(parents=True)
        odd = [folder / "notes.json", folder / "2019-13-45_bad.json", folder / "2019-01-01_a.txt"]
        for path in odd:
            path.write_text("{}", encoding="utf-8")

        self.assertEqual(notifications.prune_old_audit(self.data_dir, 365, now=NOW), 0)
        self.assertTrue(all(path.exists() for path in odd))

    def test_names_written_by_write_audit_are_dated_as_pruning_expects(self):
        """정리는 파일 이름 앞 날짜로 고른다 - 감사 기록을 쓰는 쪽 이름과 어긋나면 안 지워진다."""

        event = notifications.NotificationEvent(
            schema_version=1, event_id="0123abcd-0000", account_id="acct",
            generated_at=(NOW - timedelta(days=400)).isoformat(),
            account_name="a", account_path="/a", tier="warn", tier_label="주의",
            byte_pct=91.0, inode_pct=1.0, message="m",
        )
        result = notifications.DeliveryResult(mode=config_module.NOTIFY_MODE_OUTBOX, ok=True, detail="")
        path = notifications.write_audit(self.data_dir, event, result)
        self.assertTrue(path.exists())

        self.assertEqual(notifications.prune_old_audit(self.data_dir, 365, now=NOW), 1)
        self.assertFalse(path.exists())

    def test_no_folder_is_not_created(self):
        self.assertEqual(notifications.prune_old_audit(self.data_dir, 365, now=NOW), 0)
        self.assertFalse(notifications.audit_dir(self.data_dir).exists())


class DailyGateTests(_Case):
    def test_once_a_day_then_again_the_next_day(self):
        """수집은 15분마다다 - NFS 에서 수천 개 이름을 15분마다 훑지 않는다."""

        state = {}
        first = self.write_audit_file(NOW - timedelta(days=400), "a")

        self.assertEqual(notifications.prune_audit_daily(self.data_dir, 365, state, now=NOW), 1)
        self.assertFalse(first.exists())
        self.assertEqual(state[notifications.AUDIT_PRUNED_KEY],
                         {"on": NOW.date().isoformat(), "removed": 1})

        second = self.write_audit_file(NOW - timedelta(days=400), "b")
        later = NOW + timedelta(hours=5)
        self.assertEqual(notifications.prune_audit_daily(self.data_dir, 365, state, now=later), 0)
        self.assertTrue(second.exists())

        tomorrow = NOW + timedelta(days=1)
        self.assertEqual(notifications.prune_audit_daily(self.data_dir, 365, state, now=tomorrow), 1)
        self.assertFalse(second.exists())


class CycleTests(_Case):
    """수집 한 바퀴가 둘 다 정리한다 (df 와 재는 쪽만 가짜)."""

    def collect(self, config):
        def take_one(work, with_cmdline, **_kw):
            work()
            return servermon.ServerSample(
                sampled_at=datetime.now(timezone.utc).isoformat(), interval_seconds=15.0,
                cpu_count=4, cpu_busy_percent=10.0, cpu_iowait_percent=1.0, load_avg_1m=0.5,
                procs_blocked=0, blocked_others=0, memory_total_kb=1000,
                memory_available_kb=600, memory_used_percent=40.0,
            )

        patches = [
            patch.object(cycle.servermon, "take_one", side_effect=take_one),
            patch.object(cycle.collector, "collect_all", return_value=[]),
            patch.object(cycle.reports, "ensure_scheduled"),
            patch.object(cycle.forecast_notify, "build_forecasts", return_value=[]),
            patch.object(cycle.forecast_notify, "notify_forecasts"),
        ]
        for item in patches:
            item.start()
        try:
            cycle.run_collection_cycle(self.data_dir, config)
        finally:
            for item in reversed(patches):
                item.stop()

    def test_a_collection_prunes_old_runs_and_old_audit_files(self):
        now = datetime.now(timezone.utc)
        config = config_module.load_config(self.data_dir)
        config_module.save_config(self.data_dir, config)
        with scan_store.session(self.data_dir) as conn:
            self.add_run(conn, "old", now - timedelta(days=500))
            self.add_run(conn, "new", now - timedelta(days=2))
        old_audit = self.write_audit_file(now - timedelta(days=500))
        new_audit = self.write_audit_file(now - timedelta(days=2))

        self.collect(config)

        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(self.run_ids(conn), ["new"])
        self.assertFalse(old_audit.exists())
        self.assertTrue(new_audit.exists())
        state = notifications.load_notify_state(self.data_dir)
        self.assertEqual(state[notifications.AUDIT_PRUNED_KEY]["on"], now.date().isoformat())

    def test_a_shorter_setting_is_obeyed(self):
        now = datetime.now(timezone.utc)
        config = config_module.load_config(self.data_dir)
        config.settings.history_retention_days = 30
        config_module.save_config(self.data_dir, config)
        with scan_store.session(self.data_dir) as conn:
            self.add_run(conn, "month_ago", now - timedelta(days=40))
            self.add_run(conn, "new", now - timedelta(days=2))
        audit = self.write_audit_file(now - timedelta(days=40))

        self.collect(config)

        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(self.run_ids(conn), ["new"])
        self.assertFalse(audit.exists())


class DataFolderTests(_Case):
    """데이터 폴더 화면이 '지우지 않음' 대신 보존 일 수를 말한다."""

    def test_audit_and_runs_say_how_long_they_are_kept(self):
        config = config_module.load_config(self.data_dir)
        (self.root / "a").mkdir()
        config_module.add_account(config, "a", str(self.root / "a"), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, config)
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "run-1", "cron")
        self.write_audit_file(NOW)

        inventory = data_inventory.build(self.data_dir, config)
        items = {item.key: item for item in inventory.items}

        audit = items["data.item.audit"]
        self.assertEqual((audit.keep, audit.keep_value), (data_inventory.KEEP_DAYS, 365))
        runs = next(child for child in items["data.item.scan"].children
                    if child.key == "data.scan.runs")
        self.assertEqual((runs.keep, runs.keep_value), (data_inventory.KEEP_DAYS, 365))


if __name__ == "__main__":
    unittest.main()
