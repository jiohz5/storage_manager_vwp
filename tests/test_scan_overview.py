"""상세 스캔 현황 - 한 바퀴 진행률, 완료 일정, 지난 밤들 (`smvwp.scan_overview`).

실기에서 나온 말: "날마다 스캔을 하는데 뭘 했는지 어디까지 했는지를 모르겠다." 화면에는
계정마다 진행 숫자만 있었고 전체 그림과 끝나는 날이 없었다. 여기서 보는 것은 그 숫자가
야간 스캔이 실제로 도는 방식과 맞는가다.

시각은 시간대 없는 현지 시각으로 준다 - 시험 장비의 시간대와 상관없이 같게.
"""

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from smvwp import config as config_module
from smvwp import nightly_scan, scan_order, scan_overview, scan_store

GB = 1024 * 1024
NIGHT = SimpleNamespace(detail_scan_window_start_hour=22, detail_scan_window_end_hour=6,
                        nightly_parallel_accounts=1, detail_scan_max_age_days=14,
                        growth_alert_min_kb=100 * GB, growth_notice_pct=2.0)


def entry(name, last=None, done=0, total=0, dirs=40, speed=60.0, unseen=None, **extra):
    """스캔 상태 한 줄 (`nightly_scan.AccountScanSnapshot` 의 쓰는 칸만). 폴더 하나에 `speed` 초씩 든다."""

    values = dict(
        account_id=name, account_name=name, last_completed_at=last,
        baseline_done=done, baseline_total=total, unavailable_reason=unseen,
        current_started_at=None, current_finished_at=None, working_started_at=None,
        current_measured_kb=None, current_dirs=dirs if last else 0, previous_scan_at=None,
        pass_seconds=speed * dirs if last else None, spent_seconds=speed * done,
        eta_seconds=speed * (total - done) if total and last else None,
    )
    values.update(extra)
    return SimpleNamespace(**values)


def overview(entries, now, pass_started_at=None, samples=None, settings=NIGHT, running=False):
    config = SimpleNamespace(
        accounts=[SimpleNamespace(account_id=e.account_id, name=e.account_name, path=f"/u/{e.account_id}")
                  for e in entries],
        settings=settings,
    )
    snapshot = SimpleNamespace(accounts=entries, is_running=running, pass_started_at=pass_started_at)
    return scan_overview.build(snapshot, config, latest_samples=samples, now=now)


class PassTests(unittest.TestCase):
    NOW = datetime(2026, 10, 26, 14, 0)

    def states(self, result):
        return {item.account_id: item.state for item in result.accounts}

    def test_each_account_has_one_state(self):
        result = overview([
            entry("a", last="2026-10-25T03:00:00"),
            entry("b", last="2026-10-18T03:00:00"),
            entry("c", last="2026-10-24T03:00:00", done=17, total=40),
            entry("d", last="2026-10-25T03:00:00", unseen="unreadable"),
            entry("e"),
        ], self.NOW, pass_started_at="2026-10-22T22:00:00")
        self.assertEqual(self.states(result), {
            "a": scan_overview.DONE,     # 바퀴가 시작된 뒤에 끝냈다
            "b": scan_overview.WAITING,  # 그 전에 끝냈다
            "c": scan_overview.DOING,    # 재다 말았다
            "d": scan_overview.UNSEEN,   # 경로를 못 봤다
            "e": scan_overview.WAITING,  # 한 번도 못 끝냈다
        })

    def test_without_a_recorded_start_the_oldest_finish_is_the_start(self):
        """업데이트 직후 - 가장 오래전에 끝낸 계정은 '대기', 그 뒤에 끝낸 계정은 '끝남'."""

        result = overview([
            entry("a", last="2026-10-25T03:00:00"),
            entry("b", last="2026-10-18T03:00:00"),
        ], self.NOW)
        self.assertTrue(result.pass_estimated)
        self.assertEqual(self.states(result), {"a": scan_overview.DONE, "b": scan_overview.WAITING})

    def test_progress_is_by_time_and_leaves_out_what_cannot_be_seen(self):
        result = overview([
            entry("a", last="2026-10-25T03:00:00", dirs=30),
            entry("c", last="2026-10-20T03:00:00", done=10, total=40),
            entry("w", last="2026-10-19T03:00:00", dirs=30),
            entry("u", last="2026-10-25T03:00:00", dirs=500, unseen="empty"),
        ], self.NOW, pass_started_at="2026-10-22T22:00:00")
        self.assertEqual((result.done_dirs, result.total_dirs), (30 + 10, 30 + 40 + 30))
        self.assertEqual(result.percent, 40)

    def test_many_small_folders_do_not_make_it_almost_done(self):
        """폴더 90개를 쟀어도 남은 10개가 다섯 시간이면 거의 끝난 것이 아니다 - 큰 폴더는 쪼개져 늘 뒤에 남는다."""

        result = overview([entry("a", last="2026-10-20T03:00:00", done=90, total=100, pass_seconds=6 * 3600.0,
                                 spent_seconds=3600.0, eta_seconds=5 * 3600.0)], self.NOW,
                          pass_started_at="2026-10-22T22:00:00")
        item, = result.accounts
        self.assertAlmostEqual(item.fraction, 1 / 6)
        self.assertEqual((result.percent, item.work_seconds, item.full_seconds), (17, 5 * 3600.0, 6 * 3600.0))

    def test_remaining_accounts_go_in_the_nightly_order(self):
        """하다 만 것, 한 번도 못 끝낸 것, 오래전에 끝낸 것 (`nightly_scan._fair_order`)."""

        result = overview([
            entry("old", last="2026-10-17T03:00:00"),
            entry("older", last="2026-10-15T03:00:00"),
            entry("never"),
            entry("half", last="2026-10-24T03:00:00", done=5, total=40),
            entry("fresh", last="2026-10-25T03:00:00"),
        ], self.NOW, pass_started_at="2026-10-22T22:00:00")
        self.assertEqual([item.account_id for item in result.remaining], ["half", "never", "older", "old"])

    def test_the_stalest_is_the_one_never_finished_or_finished_longest_ago(self):
        result = overview([entry("a", last="2026-10-25T03:00:00"), entry("b", last="2026-10-17T03:00:00")],
                          self.NOW)
        self.assertEqual(result.stalest.account_id, "b")
        self.assertEqual(result.stalest.age_days(self.NOW), 9)
        result = overview([entry("a", last="2026-10-25T03:00:00"), entry("new")], self.NOW)
        self.assertEqual(result.stalest.account_id, "new")


class ChangedFirstTests(unittest.TestCase):
    """화면의 예고는 야간 스캔과 같은 순서다 (`scan_order`) - 마지막 스캔 뒤로 많이
    변한 계정이 먼저 돈다. 이번 바퀴에 이미 끝낸 계정이라도 다시 잰다."""

    NOW = datetime(2026, 10, 26, 14, 0)

    def sample(self, used):
        return SimpleNamespace(ok=True, used_kb=used, mount_point="/u", quota_used_kb=None,
                               overall_tier="normal")

    def build(self):
        return overview([
            # 이번 바퀴에 아직 - 여드레 전에 끝냈고 그 뒤로 그대로다.
            entry("quiet", last="2026-10-18T03:00:00", dirs=60, speed=60.0,
                  used_kb_at_scan=2000 * GB, current_measured_kb=2000 * GB),
            # 이번 바퀴에 이미 끝냈는데(어제) 그 뒤로 500GB 늘었다.
            entry("hot", last="2026-10-25T03:00:00", dirs=60, speed=60.0,
                  used_kb_at_scan=3000 * GB, current_measured_kb=3000 * GB),
        ], self.NOW, pass_started_at="2026-10-22T22:00:00",
            samples={"quiet": self.sample(2000 * GB), "hot": self.sample(3500 * GB)})

    def test_the_changed_account_is_first_tonight_even_if_done_this_pass(self):
        result = self.build()
        hot = next(item for item in result.accounts if item.account_id == "hot")
        quiet = next(item for item in result.accounts if item.account_id == "quiet")
        self.assertEqual((hot.order, quiet.order), (1, 2))
        self.assertEqual(hot.reason, scan_order.REASON_CHANGED)
        self.assertEqual(hot.drift_kb, 500 * GB)
        self.assertEqual([slot.account_id for slot in result.nights[0].slots], ["hot", "quiet"])

    def test_the_pass_still_counts_only_what_it_has_not_seen(self):
        """'남은 1개' - 다시 재는 계정은 이번 바퀴의 남은 계정이 아니다."""

        result = self.build()
        self.assertEqual([item.account_id for item in result.remaining], ["quiet"])
        # 끝 예상은 남은 계정이 끝나는 때다 - 앞서 다시 재는 계정의 한 시간 뒤.
        self.assertEqual(result.finish_at, datetime(2026, 10, 27, 0, 0))

    def test_the_finish_tile_counts_the_pass_not_the_rescans(self):
        """'남은 1개 · 오늘 밤 1개' - 다시 재는 계정까지 세면 "남은 1개 · 오늘 밤 2개" 다."""

        from smvwp import i18n

        i18n.set_language("ko")
        result = self.build()
        self.assertEqual(scan_overview.nights_text(result),
                         i18n.t("home.tile.night_count", night=i18n.t("overview.night.tonight"), count=1))

    def test_the_card_says_why(self):
        from smvwp import i18n

        i18n.set_language("ko")
        result = self.build()
        hot = next(item for item in result.accounts if item.account_id == "hot")
        self.assertIn("500.0 GB", scan_overview.tonight_why(hot, self.NOW))

    def test_a_quiet_account_done_this_pass_is_not_queued(self):
        result = overview([
            entry("done", last="2026-10-25T03:00:00", used_kb_at_scan=1000 * GB),
            entry("todo", last="2026-10-18T03:00:00"),
        ], self.NOW, pass_started_at="2026-10-22T22:00:00",
            samples={"done": self.sample(1001 * GB)})
        self.assertEqual([item.account_id for item in result.remaining], ["todo"])
        done = next(item for item in result.accounts if item.account_id == "done")
        self.assertIsNone(done.order)


class ScheduleTests(unittest.TestCase):
    def test_tonight_starts_at_the_window_and_spills_into_the_next_night(self):
        """밤 시간창(22~06, 8시간)에 남은 일을 순서대로 채운다 - 넘치면 다음 밤에 잇는다."""

        now = datetime(2026, 10, 26, 14, 0)
        result = overview([
            entry("a", last="2026-10-20T03:00:00", dirs=60, speed=180.0),   # 3시간
            entry("b", last="2026-10-21T03:00:00", dirs=100, speed=216.0),  # 6시간
        ], now, pass_started_at="2026-10-22T22:00:00")
        first, second = result.nights
        self.assertEqual(first.opens, datetime(2026, 10, 26, 22, 0))
        self.assertEqual([(s.account_id, s.start.hour, s.end.hour, s.carries_over) for s in first.slots],
                         [("a", 22, 1, False), ("b", 1, 6, True)])
        self.assertEqual([(s.account_id, s.resumes) for s in second.slots], [("b", True)])
        self.assertEqual(result.finish_at, datetime(2026, 10, 27, 23, 0))
        self.assertEqual(first.finished, 1)

    def test_inside_the_window_a_running_scan_goes_on_now(self):
        now = datetime(2026, 10, 27, 1, 30)
        result = overview([entry("a", last="2026-10-20T03:00:00", dirs=10, speed=60.0)], now,
                          pass_started_at="2026-10-22T22:00:00", running=True)
        night = result.nights[0]
        self.assertEqual((night.opens, night.closes), (now, datetime(2026, 10, 27, 6, 0)))
        self.assertEqual(result.finish_at, now + timedelta(minutes=10))

    def test_inside_the_window_with_nothing_running_tonight_is_over(self):
        """시간창 안인데 스캔이 안 돈다 - 이 밤의 실행은 끝났다 (다 돌았거나 멈췄다)."""

        now = datetime(2026, 10, 27, 1, 30)
        result = overview([entry("a", last="2026-10-20T03:00:00", dirs=10, speed=60.0)], now,
                          pass_started_at="2026-10-22T22:00:00")
        self.assertEqual(result.nights[0].opens, datetime(2026, 10, 27, 22, 0))

    def test_a_weekend_with_nothing_running_picks_up_at_the_next_22(self):
        """주말 이어 돌기: 일요일 아침에 도는 것이 없어도 그 주말은 안 끝났다 - 일요일
        22시에 cron 이 다시 떠 남은 계정을 잇는다 (월요일 밤이 아니다). 2026-11-29 가 일요일."""

        from types import SimpleNamespace as NS

        settings = NS(**vars(NIGHT), detail_scan_weekend_through=True)
        now = datetime(2026, 11, 29, 9, 0)
        result = overview([entry("a", last="2026-10-20T03:00:00", dirs=10, speed=60.0)], now,
                          pass_started_at="2026-11-27T22:00:00", settings=settings)
        self.assertEqual((result.nights[0].opens, result.nights[0].closes),
                         (datetime(2026, 11, 29, 22, 0), datetime(2026, 11, 30, 6, 0)))

    def test_a_half_done_account_uses_what_is_left(self):
        now = datetime(2026, 10, 26, 14, 0)
        result = overview([entry("a", last="2026-10-20T03:00:00", done=30, total=40, speed=60.0)], now,
                          pass_started_at="2026-10-22T22:00:00")
        self.assertEqual(result.finish_at, datetime(2026, 10, 26, 22, 10))

    def test_accounts_without_their_own_speed_borrow_the_others(self):
        now = datetime(2026, 10, 26, 14, 0)
        result = overview([
            entry("a", last="2026-10-25T03:00:00", dirs=40, speed=90.0),
            entry("new"),
        ], now, pass_started_at="2026-10-22T22:00:00")
        new = next(item for item in result.accounts if item.account_id == "new")
        self.assertEqual(new.total_dirs, 40)
        self.assertEqual(new.work_seconds, 40 * 90.0)
        self.assertTrue(new.guessed and new.borrowed)

    def test_the_first_pass_is_estimated_from_its_own_speed(self):
        """한 번도 못 끝낸 계정도 재는 중이면 남에게서 빌리지 않는다."""

        result = overview([entry("a", last="2026-10-25T03:00:00", dirs=40, speed=90.0),
                           entry("new", done=10, total=40, spent_seconds=3000.0, eta_seconds=9000.0)],
                          datetime(2026, 10, 26, 14, 0), pass_started_at="2026-10-22T22:00:00")
        new = next(item for item in result.accounts if item.account_id == "new")
        self.assertEqual((new.full_seconds, new.work_seconds, new.fraction), (12000.0, 9000.0, 0.25))
        self.assertTrue(new.guessed)
        self.assertFalse(new.borrowed)

    def test_nothing_left_means_no_nights(self):
        result = overview([entry("a", last="2026-10-25T03:00:00")], datetime(2026, 10, 26, 14, 0),
                          pass_started_at="2026-10-22T22:00:00")
        self.assertEqual(result.nights, [])
        self.assertIsNone(result.finish_at)

    def test_too_much_work_says_so_instead_of_a_date(self):
        result = overview([entry("huge", last="2026-10-20T03:00:00", dirs=10_000, speed=600.0)],
                          datetime(2026, 10, 26, 14, 0), pass_started_at="2026-10-22T22:00:00")
        self.assertTrue(result.beyond)
        self.assertIsNone(result.finish_at)
        self.assertEqual(len(result.nights), scan_overview.MAX_NIGHTS)


class AgeOfTheMapTests(unittest.TestCase):
    """'1~50 은 어제 값' - 스캔을 끝낸 때와 지금 쓰는 양을 견준다. 그 계정만의 값일 때만 (`test_size_since_scan`)."""

    def sample(self, used, mount, quota=None):
        return SimpleNamespace(ok=True, used_kb=used, mount_point=mount, quota_used_kb=quota)

    def changed(self, sample):
        result = overview([entry("a", last="2026-10-25T03:00:00", current_measured_kb=1000, used_kb_at_scan=1000)],
                          datetime(2026, 10, 26, 14, 0), samples={"a": sample})
        return result.accounts[0].changed_kb

    def test_a_dedicated_mount_is_the_accounts_own_usage(self):
        self.assertEqual(self.changed(self.sample(1300, "/u/a")), 300)

    def test_quota_is_the_accounts_own_usage(self):
        self.assertEqual(self.changed(self.sample(9_999_999, "/u", quota=1200)), 200)

    def test_a_shared_filesystem_is_not_compared(self):
        """df 는 파일시스템 전체의 값이다 - 견주면 "그 뒤 10TB 늘었다" 같은 거짓이 나온다."""

        self.assertIsNone(self.changed(self.sample(9_999_999, "/u")))


class HomeTextTests(unittest.TestCase):
    """홈의 계정 표 '상세 스캔' 칸, 오늘 밤 카드, 끝 예상 타일이 쓰는 글."""

    NOW = datetime(2026, 10, 26, 14, 0)

    def result(self):
        return overview([
            entry("a", last="2026-10-25T03:00:00"),
            entry("b", last="2026-10-18T03:00:00"),
            entry("c", last="2026-10-24T03:00:00", done=17, total=40),
            entry("d", last="2026-10-25T03:00:00", unseen="unreadable"),
            entry("e"),
        ], self.NOW, pass_started_at="2026-10-22T22:00:00")

    def item(self, result, account_id):
        return next(item for item in result.accounts if item.account_id == account_id)

    def test_each_state_has_its_own_chip(self):
        result = self.result()
        kinds = {key: scan_overview.home_chip(self.item(result, key), result)[1] for key in "acd"}
        self.assertEqual(kinds, {"a": "done", "c": "doing", "d": "unseen"})

    def test_the_doing_chip_says_how_far(self):
        result = self.result()
        text, _kind, note = scan_overview.home_chip(self.item(result, "c"), result)
        self.assertIn("17/40", text)
        self.assertTrue(note, "하다 만 계정은 언제 이어서 하는지 옆에 말해야 한다")

    def test_a_finished_account_needs_no_note(self):
        result = self.result()
        self.assertEqual(scan_overview.home_chip(self.item(result, "a"), result)[2], "")

    def test_why_tonight_says_what_is_left_or_that_it_never_finished(self):
        result = self.result()
        self.assertIn("23", scan_overview.tonight_why(self.item(result, "c"), self.NOW))
        never = scan_overview.tonight_why(self.item(result, "e"), self.NOW)
        self.assertEqual(never, scan_overview.i18n.t("home.tonight.why_never", count=40))

    def test_the_finish_detail_has_no_empty_tail(self):
        """한 계정이 사흘 밤을 넘게 걸리면 가까운 밤들에 끝나는 계정이 없다 -
        그때 `남은 1개 · ` 로 끝나면 무언가 빠진 것처럼 읽힌다."""

        slow = overview([entry("big", last="2026-10-18T03:00:00", dirs=2000, speed=60.0)], self.NOW)
        self.assertEqual(scan_overview.nights_text(slow), "")
        self.assertEqual(scan_overview.finish_detail(slow),
                         scan_overview.i18n.t("home.tile.finish_left", count=1))
        result = self.result()
        self.assertIn(scan_overview.nights_text(result), scan_overview.finish_detail(result))

    def test_nothing_left_has_no_finish_detail(self):
        done = overview([entry("a", last="2026-10-25T03:00:00")], self.NOW,
                        pass_started_at="2026-10-22T22:00:00")
        self.assertEqual(scan_overview.finish_detail(done), "")

    def test_nights_text_names_only_nights_that_finish_something(self):
        result = self.result()
        text = scan_overview.nights_text(result)
        finishing = [night for night in result.nights[:3] if night.finished]
        self.assertEqual(text.count(","), len(finishing) - 1)
        for night in finishing:
            self.assertIn(scan_overview.night_name(night, self.NOW), text)


class AdvancePassTests(unittest.TestCase):
    """야간 스캔이 끝날 때 '한 바퀴' 의 시작을 남긴다 (`nightly_scan.advance_pass`)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data_dir = root / "data"
        self.config = config_module.load_config(self.data_dir)
        for name in ("a", "b", "c"):
            (root / name).mkdir()
            config_module.add_account(self.config, name, str(root / name), data_dir=self.data_dir)
        self.ids = [account.account_id for account in self.config.accounts]

    def finish(self, index, at, generation=1):
        with scan_store.session(self.data_dir) as conn:
            scan_store.mark_generation_completed(conn, self.ids[index], generation, completed_at=at)

    def stored(self):
        with scan_store.session(self.data_dir) as conn:
            return scan_store.get_meta(conn, nightly_scan.PASS_STARTED_KEY)

    def test_nothing_finished_leaves_nothing(self):
        self.assertIsNone(nightly_scan.advance_pass(self.data_dir, self.config))
        self.assertIsNone(self.stored())

    def test_the_first_record_is_the_oldest_finish(self):
        self.finish(0, "2026-10-20T03:00:00")
        self.finish(1, "2026-10-18T03:00:00")
        self.assertEqual(nightly_scan.advance_pass(self.data_dir, self.config), "2026-10-18T03:00:00")
        self.assertEqual(self.stored(), "2026-10-18T03:00:00")

    def test_a_backup_without_a_location_does_not_hold_the_pass(self):
        """재지 않는 계정을 기다리면 한 바퀴가 영영 끝나지 않는다 (판 .18.3 부터)."""

        self.config.accounts[2].kind = config_module.ACCOUNT_KIND_BACKUP
        self.finish(0, "2026-10-20T03:00:00")
        self.finish(1, "2026-10-18T03:00:00")
        nightly_scan.advance_pass(self.data_dir, self.config)
        self.finish(1, "2026-10-21T03:00:00", generation=2)
        started = nightly_scan.advance_pass(self.data_dir, self.config, now=datetime(2026, 10, 21, 6, 0))
        self.assertNotEqual(started, "2026-10-18T03:00:00", "잴 수 있는 둘이 다 끝났다")

    def test_when_every_account_has_finished_the_next_pass_starts(self):
        for index, day in enumerate((20, 18, 19)):
            self.finish(index, f"2026-10-{day}T03:00:00")
        nightly_scan.advance_pass(self.data_dir, self.config)
        self.finish(1, "2026-10-21T03:00:00", generation=2)          # 가장 오래된 것을 끝냈다
        now = datetime(2026, 10, 21, 6, 0)
        started = nightly_scan.advance_pass(self.data_dir, self.config, now=now)
        self.assertEqual(scan_overview.scan_window.local_time_of(started), now)

    def test_an_unseen_account_does_not_hold_the_pass(self):
        for index, day in enumerate((20, 18, 19)):
            self.finish(index, f"2026-10-{day}T03:00:00")
        nightly_scan.advance_pass(self.data_dir, self.config)
        with scan_store.session(self.data_dir) as conn:
            scan_store.mark_unavailable(conn, self.ids[1], "empty", "", "2026-10-21T03:00:00")
        before = self.stored()
        self.assertNotEqual(nightly_scan.advance_pass(self.data_dir, self.config,
                                                      now=datetime(2026, 10, 21, 6, 0)), before)


class SnapshotFactsTests(unittest.TestCase):
    """스캔 상태가 현황에 드는 사실을 싣는다 - 측정 기간, 디렉터리 수."""

    def test_a_finished_generation_carries_its_period_and_size(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        data_dir = root / "data"
        (root / "a").mkdir()
        config = config_module.load_config(data_dir)
        account = config_module.add_account(config, "a", str(root / "a"), data_dir=data_dir)
        with scan_store.session(data_dir) as conn:
            scan_store.start_run(conn, "r1", "cron")
            scan_store.seed_checkpoints(conn, account.account_id, scan_store.BASELINE, 1, ["/a/x", "/a/y"])
            for path, size in (("/a/x", 100), ("/a/y", 50)):
                checkpoint = scan_store.next_pending(conn, account.account_id, scan_store.BASELINE, 1)
                scan_store.save_tree_entries(conn, account.account_id, 1, [(checkpoint["path"], size)],
                                             checkpoint["path"])
                scan_store.mark_done(conn, checkpoint["id"], size_kb=size)
            scan_store.mark_generation_completed(conn, account.account_id, 1)
            scan_store.finish_run(conn, "r1", "completed")
        snapshot = nightly_scan.get_status_snapshot(data_dir, config)
        item = snapshot.accounts[0]
        self.assertEqual((item.current_dirs, item.current_measured_kb), (2, 150))
        self.assertIsNotNone(item.current_started_at)
        self.assertIsNotNone(item.last_completed_at)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
