"""하루 한 바퀴 되나 (`smvwp.daily_pass`) - 등록한 계정을 평일 하루에 다 잴 수 있나, 안 되면 무엇을 더.

2026-12-16 사용자 "지금 내가 등록한 걸 꼭 하루 한 바퀴 돌릴 수 있는지 안 되는지, 그럼 자원을 더
투입해야 하는지 볼 것". 여기서 보는 것은 셈이 야간 스캔의 실제 짜임(프로젝트 몫 다음 백업 몫,
볼륨 갈래, 한 볼륨 둘은 평일 밤만)을 따르고, 막힌 곳에 맞는 것을 올리라고 하는가다.
"""

import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import daily_pass, nightly_scan, scan_overview

HOUR = 3600.0
NOW = datetime(2026, 12, 16, 14, 0)


def settings(**extra):
    values = dict(
        detail_scan_window_start_hour=22, detail_scan_window_end_hour=6,
        nightly_parallel_accounts=8, night_volume_accounts=2, checkpoint_workers=8,
        daytime_scan=False, daytime_parallel_volumes=1, daytime_walk_workers=2,
    )
    values.update(extra)
    return SimpleNamespace(**values)


def account(name, volume, backup=False):
    return SimpleNamespace(account_id=name, name=name, path=f"/{volume}/{name}", enabled=True,
                           kind_is_backup=backup, kind_is_project=not backup)


def build(spec, cron=None, **extra):
    """`spec` 은 `(이름, 볼륨, 시간, 백업?)` - 계정마다 한 바퀴에 걸리는 시간."""

    accounts = [account(name, volume, *rest[1:]) for name, volume, *rest in spec]
    hours = {name: rest[0] for name, _volume, *rest in spec}
    coverage = [scan_overview.AccountCoverage(account_id=item.account_id, name=item.name,
                                              state=scan_overview.WAITING,
                                              full_seconds=hours[item.name] * HOUR)
                for item in accounts]
    overview = scan_overview.Overview(now=NOW, running=False, pass_started_at=None, pass_estimated=True,
                                      accounts=coverage, nights=[], finish_at=None, beyond=False, runs=[])
    config = SimpleNamespace(accounts=accounts, settings=settings(**extra))
    with patch.object(nightly_scan.paths, "volume_key",
                      side_effect=lambda path, source=None: Path(path).parts[1]):
        return daily_pass.build(overview, config, cron)


def keys(result):
    return [key for key, _text, _tip in result.levers]


class VerdictTests(unittest.TestCase):
    def test_different_volumes_go_together_so_the_night_is_the_longest_lane(self):
        result = build([("a", "v1", 3), ("b", "v2", 5), ("c", "v3", 2)])
        self.assertEqual(result.verdict, daily_pass.VERDICT_NIGHT)
        self.assertAlmostEqual(result.night_seconds, 5 * HOUR)
        self.assertEqual(result.night_lanes, 3)
        self.assertEqual(result.levers, [])
        self.assertIn("여유 3시간", daily_pass.verdict_text(result))

    def test_projects_first_then_backups_add_up(self):
        """밤은 프로젝트 몫이 다 끝난 뒤 백업 몫 - 서로 다른 볼륨이어도 두 몫은 이어서 돈다."""

        result = build([("a", "v1", 5), ("b_backup", "v2", 4, True)])
        self.assertAlmostEqual(result.night_seconds, 9 * HOUR)
        self.assertEqual(result.phase_seconds, [("project", 5 * HOUR), ("backup", 4 * HOUR)])
        self.assertEqual(result.verdict, daily_pass.VERDICT_SHORT)
        self.assertAlmostEqual(result.pass_days, 9 / 8)

    def test_one_volume_shares_two_lanes_on_weeknights(self):
        result = build([("a", "v1", 5), ("b", "v1", 5), ("c", "v1", 5)])
        # [a, c] · [b] - 10시간이 가장 긴 갈래
        self.assertAlmostEqual(result.night_seconds, 10 * HOUR)
        self.assertEqual(result.night_lanes, 2)
        self.assertEqual(result.longest.names, ["a", "c"])
        self.assertTrue(result.longest.shared_volume)
        self.assertIn("same_volume", keys(result))
        three = build([("a", "v1", 5), ("b", "v1", 5), ("c", "v1", 5)], night_volume_accounts=3)
        self.assertAlmostEqual(three.night_seconds, 5 * HOUR)
        self.assertEqual(three.verdict, daily_pass.VERDICT_NIGHT)

    def test_the_cap_on_parallel_volumes_queues_other_volumes_into_one_lane(self):
        result = build([("a", "v1", 5), ("b", "v2", 5), ("c", "v3", 5)], nightly_parallel_accounts=2)
        self.assertAlmostEqual(result.night_seconds, 10 * HOUR)
        self.assertTrue(result.longest.many_volumes)
        self.assertEqual(keys(result)[0], "parallel")
        self.assertIn("동시 볼륨 2 → 3", result.levers[0][1])

    def test_one_account_longer_than_the_night_asks_for_threads(self):
        result = build([("big", "v1", 12), ("b", "v2", 1)])
        self.assertEqual(result.longest.biggest, "big")
        self.assertEqual(keys(result), ["threads", "day"])
        self.assertIn("8 → 16", result.levers[0][1])
        self.assertIn("big", result.levers[0][2])

    def test_with_everything_up_it_says_resources(self):
        result = build([("big", "v1", 40)], checkpoint_workers=32, daytime_scan=True)
        self.assertEqual(result.verdict, daily_pass.VERDICT_SHORT)
        self.assertEqual(keys(result), ["resource"])

    def test_the_daytime_adds_its_share_slower_by_its_threads(self):
        """낮 6:15~22:00 (15.75시간), 스레드 2/8 이라 네 배 느리게, 백업 몫 먼저."""

        result = build([("a", "v1", 10)], daytime_scan=True)
        self.assertAlmostEqual(result.day_hours, 15.75)
        self.assertAlmostEqual(result.day_slower, 4.0)
        self.assertAlmostEqual(result.day_seconds, 40 * HOUR)
        self.assertAlmostEqual(result.share, 8 / 10 + 15.75 / 40)
        self.assertEqual(result.verdict, daily_pass.VERDICT_DAY)
        self.assertNotIn("day", keys(result))

    def test_day_off_by_setting_or_by_cron_counts_no_daytime(self):
        self.assertEqual(build([("a", "v1", 10)]).day_hours, 0)
        cron = SimpleNamespace(available=True, daytime=False, owner="")
        self.assertEqual(build([("a", "v1", 10)], cron=cron, daytime_scan=True).day_hours, 0)

    def test_unmeasured_accounts_are_counted_as_guessed(self):
        result = build([("a", "v1", 1)])
        self.assertEqual(result.guessed, 0)
        self.assertEqual(daily_pass.build(
            scan_overview.Overview(now=NOW, running=False, pass_started_at=None, pass_estimated=True,
                                   accounts=[], nights=[], finish_at=None, beyond=False, runs=[]),
            SimpleNamespace(accounts=[], settings=settings())).verdict, daily_pass.VERDICT_NONE)

    def test_the_line_says_the_verdict_and_the_numbers(self):
        line = daily_pass.code_text(build([("a", "v1", 5), ("b_backup", "v2", 4, True)]))
        self.assertIn("하루 한 바퀴: 하루에 안 됨 · 한 바퀴 1.1일", line)
        self.assertIn("밤 8시간에 밤 한 바퀴 9시간", line)


class CoverageTests(unittest.TestCase):
    """계정마다 한 바퀴 시간 (`scan_overview.AccountCoverage.full_seconds`)."""

    def test_a_full_pass_is_every_directory_at_the_measured_speed_even_when_half_done(self):
        from tests.test_scan_overview import entry, overview

        result = overview([
            entry("a", last="2026-10-25T03:00:00", dirs=100, speed=30.0),
            entry("b", last="2026-10-24T03:00:00", done=17, total=40, dirs=40, speed=60.0),
            entry("c"),
        ], datetime(2026, 10, 26, 14, 0), pass_started_at="2026-10-22T22:00:00")
        by_id = {item.account_id: item for item in result.accounts}
        self.assertEqual(by_id["a"].full_seconds, 3000.0)
        self.assertEqual(by_id["b"].full_seconds, 2400.0)
        self.assertFalse(by_id["a"].guessed)
        # 한 번도 못 끝낸 계정은 다른 계정들의 중앙값을 빌린다
        self.assertTrue(by_id["c"].guessed)
        self.assertEqual(by_id["c"].full_seconds, 70 * 45.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
