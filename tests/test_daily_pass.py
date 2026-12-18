"""하루 한 바퀴 되나 (`smvwp.daily_pass`) - 등록한 계정을 평일 하루에 다 잴 수 있나, 안 되면 무엇을 더.

2026-12-16 사용자 "지금 내가 등록한 걸 꼭 하루 한 바퀴 돌릴 수 있는지 안 되는지, 그럼 자원을 더
투입해야 하는지 볼 것". 여기서 보는 것은 셈이 야간 스캔의 실제 짜임(프로젝트 몫 다음 백업 몫,
볼륨 갈래, 한 볼륨 둘은 평일 밤만)을 따르고, 막힌 곳에 맞는 것을 올리라고 하는가다.

2026-12-17 사용자 "백업 계정은 낮 동안 천천히, 밤엔 프로젝트가 한 바퀴 다 나오면 그때 백업" · "프로젝트
계정이 x32 여야 한 바퀴가 다 돈다면 부하에 위험한가" - 프로젝트(밤)와 백업(남은 밤 + 낮)을 따로 판정하고,
스레드는 16 까지만 권한다 (부하 시험에서 x32 는 x16 보다 빠르지 않다).

2026-12-18 사용자 "백업 계정 스캐닝은 평일 주간에 새로 생긴 dir 기준으로만" · "평일 밤이건 주말이건 프로젝트
계정들 위주로" - 낮 스캔을 켜 두면 백업은 평일 낮만 센다 (남은 밤은 없다). 담기는 위치가 없는 백업 계정은
재지 않으니 세지 않는다.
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


def account(name, volume, backup=False, roots=True):
    return SimpleNamespace(account_id=name, name=name, path=f"/{volume}/{name}", enabled=True,
                           kind_is_backup=backup, kind_is_project=not backup,
                           backup_roots=[f"/{volume}/{name}/in"] if backup and roots else [])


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

    def test_projects_first_then_backups_in_what_is_left_of_the_night(self):
        """밤은 프로젝트 몫이 다 끝난 뒤 백업 몫 - 서로 다른 볼륨이어도 두 몫은 이어서 돈다. 낮이 없으면
        백업은 남은 밤 3시간뿐이라 4시간짜리 백업이 모자란다 - 모자란 것은 프로젝트가 아니라 백업."""

        result = build([("a", "v1", 5), ("b_backup", "v2", 4, True)])
        self.assertAlmostEqual(result.night_seconds, 9 * HOUR)
        self.assertEqual(result.phase_seconds, [("project", 5 * HOUR), ("backup", 4 * HOUR)])
        self.assertGreaterEqual(result.project_share, 1)
        self.assertAlmostEqual(result.backup_share, 3 / 4)
        self.assertEqual(result.verdict, daily_pass.VERDICT_SHORT)
        self.assertEqual(result.short_of, "backup")
        self.assertAlmostEqual(result.pass_days, 4 / 3)
        self.assertEqual(keys(result), ["day"])
        self.assertEqual(daily_pass.verdict_text(result), "백업 한 바퀴 1.3일")

    def test_projects_at_night_and_backups_by_day_is_enough(self):
        """사용자 짜임 그대로 - 프로젝트 5시간은 밤 8시간에, 백업 6시간은 남은 밤 3시간 + 낮에. 예전에는
        밤에 둘을 다 합쳐 모자란다며 '계정 안 스레드 16 → 32' 를 권했다."""

        result = build([("a", "v1", 5), ("b_backup", "v2", 6, True)], daytime_scan=True,
                       checkpoint_workers=16, daytime_walk_workers=8)
        self.assertEqual(result.verdict, daily_pass.VERDICT_DAY)
        self.assertEqual(result.levers, [])
        self.assertAlmostEqual(result.day_slower, 2.0)
        self.assertAlmostEqual(result.day_seconds, 12 * HOUR)   # 낮은 백업만, 두 배 느리게
        self.assertAlmostEqual(result.backup_share, 15.75 / 12)  # 남은 밤은 백업에 쓰지 않는다 (12-18)
        self.assertEqual(daily_pass.verdict_text(result), "밤 프로젝트 · 낮 백업으로 됨")

    def test_with_the_daytime_scan_on_the_backup_gets_no_night(self):
        """사용자 "평일 밤이건 주말이건 프로젝트 계정들 위주로" - 판 .18.2 까지는 프로젝트가 끝나고 남은 밤
        3시간을 백업 몫에 쳤다. 이제 밤은 프로젝트만 - 밤 몫 · 밤만으로 됨 판정에 백업이 없다."""

        result = build([("a", "v1", 5), ("b_backup", "v2", 6, True)], daytime_scan=True,
                       checkpoint_workers=16, daytime_walk_workers=8)
        self.assertFalse(result.backup_at_night)
        self.assertEqual(result.backup_night_share, 0.0)
        self.assertAlmostEqual(result.night_seconds, 5 * HOUR, msg="밤은 프로젝트 몫만")
        small = build([("a", "v1", 1), ("b_backup", "v2", 1, True)], daytime_scan=True)
        self.assertNotEqual(small.verdict, daily_pass.VERDICT_NIGHT, "백업은 밤에 안 도니 '밤만으로 됨' 이 아니다")
        self.assertEqual(small.verdict, daily_pass.VERDICT_DAY)

    def test_a_backup_without_a_location_is_not_counted(self):
        """담기는 위치가 없는 백업 계정은 재지 않는다 (`nightly_scan.scan_roots`) - 셀 것도 없다."""

        result = build([("a", "v1", 5), ("b_backup", "v2", 6, True, False)], daytime_scan=True)
        self.assertEqual((result.accounts, result.backups), (1, 0))
        self.assertEqual(result.verdict, daily_pass.VERDICT_NIGHT)

    def test_the_daytime_does_not_count_projects(self):
        """낮은 백업 몫 - 프로젝트만 있으면 낮 몫이 없다 (프로젝트는 밤에 끝나야 한다)."""

        result = build([("a", "v1", 10)], daytime_scan=True)
        self.assertEqual(result.day_seconds, 0)
        self.assertEqual(result.short_of, "project")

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

    def test_one_account_longer_than_the_night_asks_for_threads_up_to_16(self):
        result = build([("big", "v1", 12), ("b", "v2", 1)])
        self.assertEqual(result.longest.biggest, "big")
        self.assertEqual(result.short_of, "project")
        self.assertEqual(keys(result), ["threads"])
        self.assertIn("8 → 16", result.levers[0][1])
        self.assertIn("big", result.levers[0][2])
        self.assertEqual(daily_pass.verdict_text(result), "프로젝트가 밤에 안 끝남 · 한 바퀴 1.5밤")

    def test_threads_are_never_asked_past_16(self):
        """부하 시험(T1216.9) 에서 x32 는 x16 보다 빠르지 않았다 - 1x16 26.4천/초 · 1x32 21.9천, 7x16 143천 ·
        7x32 149천. 16 이면 스레드를 권하지 않고, 계정 하나가 밤보다 길다고 말한다."""

        for threads in (16, 32):
            result = build([("big", "v1", 12), ("b", "v2", 1)], checkpoint_workers=threads)
            self.assertNotIn("threads", keys(result))
            self.assertEqual(keys(result), ["one_account"])
            self.assertIn("big 은 1.5밤에 한 바퀴", result.levers[0][1])
            self.assertIn("x32", result.levers[0][2])

    def test_with_everything_up_it_says_resources(self):
        """한 볼륨 넷이 한 볼륨 셋(끝)으로 [a, d] · [b] · [c] - 가장 긴 갈래 10시간, 계정 하나는 5시간."""

        result = build([("a", "v1", 5), ("b", "v1", 5), ("c", "v1", 5), ("d", "v1", 5)],
                       checkpoint_workers=16, night_volume_accounts=3, daytime_scan=True)
        self.assertEqual(result.verdict, daily_pass.VERDICT_SHORT)
        self.assertEqual(keys(result), ["resource"])

    def test_backups_short_by_day_ask_for_daytime_strength(self):
        result = build([("a", "v1", 2), ("x_backup", "v2", 40, True), ("y_backup", "v3", 40, True)],
                       daytime_scan=True, checkpoint_workers=16, daytime_walk_workers=8)
        self.assertEqual(result.short_of, "backup")
        self.assertEqual(keys(result), ["day_volumes", "day_threads"])
        self.assertIn("낮 동시 볼륨 1 → 2", result.levers[0][1])
        self.assertIn("낮 스레드 8 → 16", result.levers[1][1])
        up = build([("a", "v1", 2), ("x_backup", "v2", 400, True)], daytime_scan=True,
                   checkpoint_workers=16, daytime_walk_workers=16)
        self.assertEqual(keys(up), ["backup_days"])

    def test_the_daytime_adds_its_share_slower_by_its_threads(self):
        """낮 6:15~22:00 (15.75시간), 스레드 4/8 이라 두 배 느리게, 백업만."""

        result = build([("a", "v1", 4), ("b_backup", "v2", 6, True)], daytime_scan=True, daytime_walk_workers=4)
        self.assertAlmostEqual(result.day_hours, 15.75)
        self.assertAlmostEqual(result.day_slower, 2.0)
        self.assertAlmostEqual(result.day_seconds, 12 * HOUR)
        self.assertAlmostEqual(result.backup_share, 15.75 / 12)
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
        self.assertIn("하루 한 바퀴: 백업 한 바퀴 1.3일", line)
        self.assertIn("밤 8시간 · 프로젝트 한 바퀴 5시간 · 백업 하루에 75%", line)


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
