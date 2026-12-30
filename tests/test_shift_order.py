"""낮은 백업 계정 위주, 밤은 프로젝트 계정 위주 (2026-12-13, 사용자 결정).

사용자: "낮엔 백업계정위주 밤엔 프로젝트계정위주로 가볼까?" - 프로젝트 계정은 낮에
사람들이 일하며 계속 바뀌니 일이 끝난 밤에 재고, 백업할 때만 쓰이는 큰 백업 계정은
낮에 잰다.

예전 순서는 계정 종류를 보지 않았다. 그리고 밤에는 볼륨 갈래마다 따로 돌아, 백업만 있는
볼륨의 갈래가 밤에 백업을 재 버렸다 - 순서만 바꿔서는 낮에 잴 백업이 남지 않는다. 그래서
몫이 아닌 계정은 몫인 계정 뒤에 선다 - 낮은 몫이 다 끝난 뒤에, 밤은 걸 프로젝트가 없는 빈 갈래에서
(2026-12-30 부터, `test_backup_in_free_lane`).

2026-12-29 사용자 "평일 밤도 장비를 놀게 할 필요 없으니 프로젝트 계정 스캐닝이 끝났다면 백업 계정도" - 낮 스캔을
켜 두었든 껐든 어느 밤이나 프로젝트 뒤 남은 시간에 백업이 돈다 (판 .18.3 ~ .26.2 는 켜 두면 밤에 열지 않았다).
백업 계정은 계정 설정의 담기는 위치 아래만 재므로 (`nightly_scan.scan_roots`) 시험 계정마다 위치를 준다.
"""

import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import loadwatch, nightly_scan, scan_order, scan_overview, tiers
from tests.test_scan_load import _ScanHarness
from tests.test_scan_overview import NIGHT, entry

NOW = datetime(2026, 12, 14, 23, 0)


def cand(name, index, days_ago=None, later=False, in_progress=False):
    return scan_order.Candidate(
        account_id=name, index=index, in_progress=in_progress,
        last_completed_at=NOW - timedelta(days=days_ago) if days_ago is not None else None,
        drift_kb=None, threshold_kb=0, tier=tiers.NORMAL, later=later,
    )


class OrderTests(unittest.TestCase):
    def test_the_other_shift_waits_even_when_it_was_left_half_done(self):
        result = scan_order.order([
            cand("backup_half", 0, days_ago=3, later=True, in_progress=True),
            cand("backup_new", 1, later=True),
            cand("project_old", 2, days_ago=5),
            cand("project_fresh", 3, days_ago=1),
        ], NOW, 14)
        self.assertEqual([item.account_id for item, _ in result],
                         ["project_old", "project_fresh", "backup_half", "backup_new"])
        self.assertEqual([scan_order.deferred(item, reason) for item, reason in result],
                         [False, False, True, True])

    def test_an_overdue_account_of_the_other_shift_does_not_starve(self):
        """한쪽 몫이 시간대를 늘 다 써도 상한(14일)을 넘긴 계정은 앞에 선다."""

        result = scan_order.order([
            cand("project", 0, days_ago=2),
            cand("backup_stale", 1, days_ago=20, later=True),
        ], NOW, 14)
        self.assertEqual([item.account_id for item, _ in result], ["backup_stale", "project"])
        self.assertFalse(scan_order.deferred(*result[0]))

    def test_at_night_projects_go_first_even_before_an_overdue_backup(self):
        """2026-12-16 사용자 "밤엔 프로젝트 계정 먼저" - 상한을 넘긴 백업도 프로젝트 뒤 (낮 몫에서 맨 앞)."""

        result = scan_order.order([
            cand("project", 0, days_ago=2),
            cand("backup_stale", 1, days_ago=20, later=True),
        ], NOW, 14, strict=True)
        self.assertEqual([item.account_id for item, _ in result], ["project", "backup_stale"])
        self.assertTrue(scan_order.deferred(*result[1], strict=True))

    def test_strict_only_at_night_and_only_while_the_day_scan_is_on(self):
        on, off = SimpleNamespace(daytime_scan=True), SimpleNamespace(daytime_scan=False)
        self.assertTrue(nightly_scan.strict_shift(False, on))
        self.assertFalse(nightly_scan.strict_shift(True, on), "낮은 예전처럼 상한을 넘긴 것이 앞에")
        self.assertFalse(nightly_scan.strict_shift(False, off), "낮 스캔이 꺼지면 백업이 돌 때가 밤뿐")


class _KindHarness(_ScanHarness):
    """계정 a · b 는 프로젝트, c 는 백업 - 셋 다 다른 볼륨."""

    def setUp(self):
        super().setUp()
        self.config.settings.detail_scan_weekend_through = False
        for account in self.accounts:
            account.kind = config_module.ACCOUNT_KIND_PROJECT
            # 백업이 되는 시험이 있어 모두에게 담기는 위치 (프로젝트는 쓰지 않는다)
            landing = Path(account.path) / "in"
            landing.mkdir()
            account.backup_roots = [str(landing).replace("\\", "/")]
        self.accounts[2].kind = config_module.ACCOUNT_KIND_BACKUP
        patcher = patch.object(loadwatch.VolumeGate, "POLL_SECONDS", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.events = []
        self._lock = threading.Lock()
        real = nightly_scan._process_account

        def spy(conn, data_dir, account, *args, **kwargs):
            with self._lock:
                self.events.append(("start", account.name))
            try:
                return real(conn, data_dir, account, *args, **kwargs)
            finally:
                with self._lock:
                    self.events.append(("end", account.name))

        patcher = patch.object(nightly_scan, "_process_account", side_effect=spy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def starts(self):
        return [name for kind, name in self.events if kind == "start"]


class NightTests(_KindHarness, unittest.TestCase):
    def test_backups_start_only_when_no_project_waits_for_a_lane(self):
        """낮 스캔을 켜 두었든 껐든 평일 밤에도 (2026-12-29) - 판 .18.3 ~ .26.2 는 켜 두면 밤에 백업이 없었다. 프로젝트가
        모두 끝나기를 기다리던 것은 판 .29.5 까지다 (2026-12-30)."""

        for daytime in (False, True):
            with self.subTest(daytime=daytime):
                self.config.settings.daytime_scan = daytime
                self.events.clear()
                night = self.WEEKDAY_NIGHT + timedelta(days=int(daytime))
                self.backups_follow(self._run(now=night, parallel_accounts=2))

    def backups_follow(self, summary):
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(sorted(o.account_name for o in summary.accounts), ["a", "b", "c"])
        backup_start = self.events.index(("start", "c"))
        for name in ("a", "b"):
            self.assertLess(self.events.index(("start", name)), backup_start,
                            f"백업 c 가 프로젝트 {name} 보다 먼저 갈래를 받았다: {self.events}")
        self.assertTrue([event for event in self.events[:backup_start] if event[0] == "end"], "빈 갈래가 난 뒤에")
        self.assertEqual(summary.parallel_accounts, 2, "기록은 실제로 동시에 돈 수")

    def test_when_the_night_runs_out_after_the_projects_the_backups_wait(self):
        # 이번에는 백업이 설정의 맨 앞 - 예전 순서(설정 순)면 백업부터 돌았다.
        self.accounts[0].kind = config_module.ACCOUNT_KIND_BACKUP
        self.accounts[2].kind = config_module.ACCOUNT_KIND_PROJECT
        done = {"projects": False}
        finished = set()

        def deadline(*_args, **_kwargs):
            return lambda: done["projects"]

        real = nightly_scan._process_account

        def mark(conn, data_dir, account, *args, **kwargs):
            outcome = real(conn, data_dir, account, *args, **kwargs)
            finished.add(account.name)
            done["projects"] = {"b", "c"} <= finished
            return outcome

        with patch.object(nightly_scan, "_deadline", side_effect=deadline), \
                patch.object(nightly_scan, "_process_account", side_effect=mark):
            summary = self._run(now=self.WEEKDAY_NIGHT, parallel_accounts=1)
        self.assertEqual(summary.status, nightly_scan.STATUS_PAUSED)
        self.assertEqual(sorted(o.account_name for o in summary.accounts), ["b", "c"])


def _strict_of(harness, **kwargs) -> bool:
    real = nightly_scan._fair_plan
    seen = {}

    def spy(*args, **inner):
        seen.update(inner)
        return real(*args, **inner)

    with patch.object(nightly_scan, "_fair_plan", side_effect=spy):
        harness._run(**kwargs)
    return seen["strict"]


class StrictRunTests(_KindHarness, unittest.TestCase):
    def test_the_night_run_puts_projects_strictly_first_and_the_day_run_does_not(self):
        self.assertTrue(_strict_of(self, now=self.WEEKDAY_NIGHT, parallel_accounts=3))
        self.assertFalse(_strict_of(self, now=datetime(2026, 11, 30, 12, 0)))


class SameVolumeRunTests(_KindHarness, unittest.TestCase):
    def per_volume(self, **kwargs) -> int:
        real = nightly_scan.plan_lanes
        seen = []

        def spy(accounts, parallel, per_volume=1):
            seen.append(per_volume)
            return real(accounts, parallel, per_volume)

        with patch.object(nightly_scan, "plan_lanes", side_effect=spy):
            self._run(**kwargs)
        return max(seen)

    def test_nights_and_weekends_share_a_volume_and_the_weekday_daytime_does_not(self):
        self.config.settings.night_volume_accounts = 3
        self.assertEqual(self.per_volume(now=self.WEEKDAY_NIGHT, parallel_accounts=3), 3)
        self.assertEqual(self.per_volume(now=self.FRIDAY_NIGHT, parallel_accounts=3), 3)
        self.assertEqual(self.per_volume(now=datetime(2026, 11, 30, 12, 0)), 1)


class DayTests(_KindHarness, unittest.TestCase):
    MONDAY_NOON = datetime(2026, 11, 30, 12, 0)

    def test_the_day_takes_the_backup_first(self):
        summary = self._run(now=self.MONDAY_NOON)
        self.assertTrue(summary.daytime)
        self.assertEqual(self.starts(), ["c", "a", "b"])

    def test_an_account_named_like_a_backup_counts_as_one_when_its_role_is_unset(self):
        """실기는 역할을 정해 두지 않는다 - `pd_backup` 같은 이름이 말한다 (헬스체크와 같은 눈)."""

        for account in self.accounts:
            account.kind = config_module.ACCOUNT_KIND_UNSET
        self.accounts[1].name = "pd_backup"
        self._run(now=self.MONDAY_NOON)
        self.assertEqual(self.starts(), ["pd_backup", "a", "c"])


class PreviewTests(unittest.TestCase):
    """홈의 '오늘 밤' 예고도 같은 순서 - 백업은 프로젝트 뒤."""

    def test_the_night_preview_puts_backups_after_projects(self):
        entries = [entry("pd_backup"), entry("proj_old", last="2026-10-15T03:00:00"),
                   entry("proj", last="2026-10-17T03:00:00")]
        config = SimpleNamespace(
            accounts=[SimpleNamespace(account_id=e.account_id, name=e.account_name, path=f"/u/{e.account_id}",
                                      backup_roots=[f"/u/{e.account_id}/in"]) for e in entries],
            settings=NIGHT,
        )
        snapshot = SimpleNamespace(accounts=entries, is_running=False,
                                   pass_started_at="2026-10-22T22:00:00")
        result = scan_overview.build(snapshot, config, now=datetime(2026, 10, 26, 14, 0))
        self.assertEqual([item.account_id for item in result.remaining], ["proj_old", "proj", "pd_backup"])

    def test_an_overdue_backup_also_waits_in_the_night_preview(self):
        entries = [entry("pd_backup", last="2026-08-01T03:00:00"), entry("proj", last="2026-10-17T03:00:00")]
        config = SimpleNamespace(
            accounts=[SimpleNamespace(account_id=e.account_id, name=e.account_name, path=f"/u/{e.account_id}",
                                      backup_roots=[f"/u/{e.account_id}/in"]) for e in entries],
            settings=NIGHT,
        )
        snapshot = SimpleNamespace(accounts=entries, is_running=False,
                                   pass_started_at="2026-10-22T22:00:00")
        result = scan_overview.build(snapshot, config, now=datetime(2026, 10, 26, 14, 0))
        self.assertEqual([item.account_id for item in result.queue], ["proj", "pd_backup"])
        self.assertEqual(result.queue[1].reason, scan_order.REASON_OVERDUE)


if __name__ == "__main__":
    unittest.main()
