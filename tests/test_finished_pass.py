"""다 돈 바퀴는 다음 밤이 열릴 때까지 '끝난 것' 이다 (2026-12-31).

사용자: "이 바퀴가 0% + 이 밤 +1% 로 나옴. 오늘은 평일이고 오늘 밤도 돌 텐데?" - 실기는 밤마다 아홉 계정을 다 끝낸다. 그런데
마지막 계정이 끝나는 순간 다음 바퀴로 넘어가 (`nightly_scan.advance_pass`) 아침부터 밤까지 하루 종일 `0% · 대기 9` 였다.

- 다 돌았으면 다음 시간창이 열릴 때까지 100% 이고, 일정은 다음 바퀴의 것이다.
- 휴일 구간은 계정마다 한 바퀴만이다 (2026-12-26 결정) - 토요일에 '오늘 밤 9개' 라 하면 거짓이다. 다음은 월요일 밤이다.
- 지난밤 표의 '이 바퀴' 는 그 밤에 재던 바퀴다 - `100% · 지난밤 +100%`. '이 밤' 은 오늘 밤으로 읽힌다.
- 휴일 구간의 실행이라고 '지난 주말' 이라 하지 않는다 - 신정 아침에 어젯밤 것이 일주일 전 것으로 읽힌다.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import config as config_module
from smvwp import (
    daily_pass, field_check, i18n, night_story, nightly_scan, run_history, scan_order, scan_overview, scan_store,
)
from smvwp.scan_overview import DOING, DONE, UNSEEN, WAITING
from tests.test_scan_overview import NIGHT, entry

NAMES = tuple("abc")
# 2026-12-29 (화) 22시에 연 밤 - 다음 날 새벽에 모두 끝났다
OPENED = datetime(2026, 12, 29, 22, 0)
ENDED = datetime(2026, 12, 30, 1, 24)
ROLLED = "2026-12-30T01:25:00"           # 그때 스캔이 남긴 다음 바퀴의 시작
BEFORE = "2026-12-29T02:10:00"           # 이 바퀴의 시작 (앞 밤이 끝난 때)
WEEKEND = SimpleNamespace(**vars(NIGHT), detail_scan_weekend_through=True)
HOLIDAYS = SimpleNamespace(**vars(WEEKEND), detail_scan_legal_holidays=True)


def night_of(opened=OPENED, names=NAMES, minutes=(40, 110, 204)):
    """`opened` 에 연 밤에 모두 끝낸 계정들."""

    return [entry(name, last=(opened + timedelta(minutes=took)).isoformat(), speed=took * 60 / 40,
                  current_started_at=(opened + timedelta(minutes=1)).isoformat(),
                  current_finished_at=(opened + timedelta(minutes=took)).isoformat())
            for name, took in zip(names, minutes)]


def told(entries, now, stored=ROLLED, previous=BEFORE, running=False, settings=NIGHT, samples=None):
    config = SimpleNamespace(settings=settings, accounts=[
        SimpleNamespace(account_id=item.account_id, name=item.account_name, path=f"/u/{item.account_id}")
        for item in entries])
    snapshot = SimpleNamespace(accounts=entries, is_running=running, pass_started_at=stored, pass_previous_at=previous)
    return scan_overview.build(snapshot, config, latest_samples=samples, now=now)


def states(result):
    return "".join({DONE: "D", DOING: "i", WAITING: "w", UNSEEN: "u"}[item.state] for item in result.accounts)


class RestTests(unittest.TestCase):
    def test_a_finished_pass_stays_finished_until_the_next_night(self):
        entries = night_of()
        for now in (datetime(2026, 12, 30, 1, 30), datetime(2026, 12, 30, 10, 0), datetime(2026, 12, 30, 21, 59)):
            with self.subTest(now=now):
                result = told(entries, now)
                self.assertEqual((result.percent, states(result)), (100, "DDD"))
                self.assertEqual(result.remaining, [], "이번 바퀴에 남은 계정은 없다")
                self.assertEqual(result.next_start, datetime(2026, 12, 30, 22, 0))
                self.assertEqual(result.nights[0].opens, datetime(2026, 12, 30, 22, 0))
                self.assertEqual(sorted(slot.account_id for slot in result.nights[0].slots), list(NAMES),
                                 "일정은 다음 바퀴의 것 - 오늘 밤 모두")
        opened = told(entries, datetime(2026, 12, 30, 22, 1), running=True)
        self.assertEqual((opened.percent, states(opened), opened.next_start), (0, "www", None), "밤이 열리면 새 바퀴")

    def test_right_after_the_update_the_start_of_that_pass_is_not_known(self):
        """앞 판은 바퀴를 넘길 때 앞 바퀴의 시작을 남기지 않았다 - 판을 올린 날에도 맞아야 한다."""

        result = told(night_of(), datetime(2026, 12, 30, 10, 0), previous=None)
        self.assertEqual((result.percent, states(result)), (100, "DDD"))
        self.assertEqual(result.next_start, datetime(2026, 12, 30, 22, 0))

    def test_everything_is_done_while_the_run_is_still_wrapping_up(self):
        """마지막 계정이 끝나고 스캔이 이름 목록 · 요약을 쓰는 동안 - 아직 바퀴를 넘기지 않았다."""

        result = told(night_of(), datetime(2026, 12, 30, 1, 24, 30), stored=BEFORE, previous=None, running=True)
        self.assertEqual((result.percent, states(result)), (100, "DDD"))
        self.assertEqual(result.nights[0].opens, datetime(2026, 12, 30, 22, 0), "이 밤에 두 번 재지 않는다")

    def test_a_holiday_stretch_measures_each_account_once(self):
        """12/25 (금 · 성탄절) 22시 ~ 12/28 (월) 06시가 한 구간이다. 토요일 새벽에 다 끝났으면 다음은 월요일 밤이다."""

        friday = datetime(2026, 12, 25, 22, 0)
        entries, rolled = night_of(friday), "2026-12-26T01:25:00"
        for now in (datetime(2026, 12, 26, 2, 0), datetime(2026, 12, 26, 23, 0), datetime(2026, 12, 27, 12, 0),
                    datetime(2026, 12, 28, 10, 0)):
            for running in (False, True):
                with self.subTest(now=now, running=running):
                    result = told(entries, now, stored=rolled, settings=WEEKEND, running=running)
                    self.assertEqual((result.percent, states(result)), (100, "DDD"))
                    self.assertEqual(result.next_start, datetime(2026, 12, 28, 22, 0))
                    self.assertEqual([night.opens for night in result.nights], [datetime(2026, 12, 28, 22, 0)])
        self.assertEqual(states(told(entries, datetime(2026, 12, 28, 22, 1), stored=rolled, settings=WEEKEND)), "www")

    def test_an_account_measured_in_this_stretch_is_not_forecast_for_it_again(self):
        """아직 도는 바퀴에서도 같다 - 그 뒤로 많이 변해 '다시 잴' 계정이라도 이 구간에는 건너뛴다 (`_skip_done_tonight`)."""

        gb = 1024 * 1024
        friday = datetime(2026, 12, 25, 22, 0)
        done, *_rest = night_of(friday)
        done.used_kb_at_scan, done.current_measured_kb = 1000 * gb, 1000 * gb
        huge = entry("z", last="2026-12-20T03:00:00", done=10, total=40, speed=3600.0)
        grown = SimpleNamespace(ok=True, used_kb=2000 * gb, mount_point="/u/a", quota_used_kb=None, overall_tier="normal")
        result = told([done, huge], datetime(2026, 12, 26, 12, 0), stored="2026-12-24T01:00:00", previous=None,
                      settings=WEEKEND, samples={"a": grown})
        self.assertEqual(states(result), "Di")
        self.assertEqual([(night.opens.day, [slot.account_id for slot in night.slots]) for night in result.nights],
                         [(26, ["z"]), (28, ["a"])])

    def test_an_account_added_meanwhile_waits(self):
        result = told([*night_of(), entry("new")], datetime(2026, 12, 30, 10, 0))
        self.assertEqual(states(result), "DDDw")
        self.assertLess(result.percent, 100)
        self.assertEqual([item.account_id for item in result.remaining], ["new"])
        turns = [slot.account_id for slot in result.nights[0].slots]
        self.assertEqual((turns[0], sorted(turns)), ("new", ["a", "b", "c", "new"]), "새 계정이 먼저")

    def test_measuring_one_by_hand_in_the_day_does_not_undo_the_others(self):
        for previous in (BEFORE, None):
            entries = night_of()
            entries[1].last_completed_at = "2026-12-30T14:20:00"
            with self.subTest(previous=previous):
                result = told(entries, datetime(2026, 12, 30, 15, 0), previous=previous)
                self.assertEqual((result.percent, states(result)), (100, "DDD"))
            entries[2].baseline_done, entries[2].baseline_total = 4, 40
            entries[2].spent_seconds, entries[2].eta_seconds = 600.0, 5400.0
            with self.subTest(previous=previous, part="재는 중"):
                result = told(entries, datetime(2026, 12, 30, 15, 0), previous=previous, running=True)
                self.assertEqual(states(result), "DDi", "지금 재는 것은 재는 중이다")
                self.assertLess(result.percent, 100)

    def test_what_the_day_scan_finished_rests_until_tonight(self):
        """백업은 낮에 끝내기도 한다 - 마지막 것이 오후 두 시에 끝났으면 오늘 밤이 다음 바퀴다."""

        entries = night_of()
        entries[2].last_completed_at = "2026-12-30T14:00:00"
        result = told(entries, datetime(2026, 12, 30, 14, 30), stored="2026-12-30T14:01:00")
        self.assertEqual((result.percent, result.next_start), (100, datetime(2026, 12, 30, 22, 0)))
        # 낮 스캔이 밤이 열린 뒤에 마무리했다 - 그 밤은 그래도 다음 바퀴다
        entries[2].last_completed_at = "2026-12-30T21:58:00"
        result = told(entries, datetime(2026, 12, 30, 22, 5), stored="2026-12-30T22:00:40", running=True)
        self.assertEqual((states(result), result.next_start), ("www", None))

    def test_a_pass_over_several_nights_is_whole_too(self):
        """첫 밤에 a · b, 둘째 밤에 c 를 끝냈다 - 넘긴 뒤에는 a · b 도 끝난 것이다."""

        first, second = datetime(2026, 12, 28, 22, 0), OPENED
        halfway = [*night_of(first, "ab"), entry("c", last="2026-12-27T03:00:00", done=3, total=40)]
        going = told(halfway, datetime(2026, 12, 30, 0, 30), stored="2026-12-28T02:00:00", previous=None, running=True)
        self.assertEqual((states(going), going.next_start), ("DDi", None))
        entries = [*night_of(first, "ab"), *night_of(second, "c", (204,))]
        for previous in ("2026-12-28T02:00:00", None):
            with self.subTest(previous=previous):
                result = told(entries, datetime(2026, 12, 30, 9, 0), previous=previous)
                self.assertEqual((result.percent, states(result)), (100, "DDD"))
        # 다음 밤이 열렸고 a 만 다시 끝냈다
        entries[0].last_completed_at = "2026-12-30T23:00:00"
        later = told(entries, datetime(2026, 12, 31, 9, 0), previous="2026-12-28T02:00:00")
        self.assertEqual((states(later), later.next_start), ("Dww", None))

    def test_the_first_whole_night_of_a_new_installation(self):
        """처음 남긴 시작은 가장 먼저 끝낸 계정의 때다 (어림) - 한 밤에 모두 끝냈으면 그래도 다 돈 것이다."""

        for stored in (None, night_of()[0].last_completed_at):
            with self.subTest(stored=stored):
                result = told(night_of(), datetime(2026, 12, 30, 10, 0), stored=stored, previous=None)
                self.assertEqual((result.percent, states(result)), (100, "DDD"))
        spread = [entry("a", last="2026-12-10T03:00:00"), entry("b", last="2026-12-30T01:00:00")]
        self.assertEqual(states(told(spread, datetime(2026, 12, 30, 10, 0), stored=None, previous=None)), "wD",
                         "여러 날에 걸친 옛 자료는 예전처럼 어림한다")

    def test_an_account_we_cannot_see_does_not_matter(self):
        result = told([*night_of(), entry("gone", last="2026-12-01T03:00:00", unseen="missing")],
                      datetime(2026, 12, 30, 10, 0))
        self.assertEqual((states(result), result.percent), ("DDDu", 100))
        nothing = told([entry("gone", last="2026-12-01T03:00:00", unseen="missing")], datetime(2026, 12, 30, 10, 0))
        self.assertEqual((states(nothing), nothing.nights, nothing.next_start), ("u", [], None))

    def test_the_pass_began_when_the_first_folder_was_measured(self):
        """바퀴를 넘긴 때(새벽 1시 25분)는 화면의 '바퀴 시작' 이 아니다 - 그때는 아무것도 재지 않았다."""

        first = OPENED + timedelta(minutes=1)
        self.assertEqual(told(night_of(), datetime(2026, 12, 30, 10, 0)).pass_started_at, first)
        self.assertEqual(told(night_of(), datetime(2026, 12, 30, 10, 0), previous=None).pass_started_at, first)
        entries = night_of()
        self.assertEqual(told(entries, datetime(2026, 12, 30, 22, 0, 30)).pass_started_at, datetime(2026, 12, 30, 22, 0),
                         "막 열린 바퀴 - 아직 잰 것이 없다")
        entries[0].baseline_done, entries[0].baseline_total = 4, 40
        entries[0].working_started_at = "2026-12-30T22:03:00"
        self.assertEqual(told(entries, datetime(2026, 12, 30, 22, 30), running=True).pass_started_at,
                         datetime(2026, 12, 30, 22, 3))

    def test_hundred_means_all_and_zero_means_nothing(self):
        """99.7% 를 100% 라 하면 '남은 1개' 와 어긋나고, 0.3% 를 0% 라 하면 안 돈 것 같다."""

        self.assertEqual([scan_overview.percent_of(share) for share in (0.0, 0.001, 0.5, 0.998, 1.0)], [0, 1, 50, 99, 100])
        almost = told([*night_of(minutes=(400, 400, 400)), entry("tiny", last="2026-12-20T03:00:00", speed=1.0)],
                      datetime(2026, 12, 31, 0, 30), stored="2026-12-29T02:00:00", previous=None, running=True)
        self.assertEqual((states(almost), almost.percent), ("DDDw", 99))


class RestTextTests(unittest.TestCase):
    """다 돈 뒤의 글 - '다음 바퀴' 의 것은 다음 바퀴라고 말한다."""

    def setUp(self):
        i18n.set_language("ko")
        self.addCleanup(i18n.set_language, "ko")
        self.rest = told(night_of(), datetime(2026, 12, 30, 10, 0))

    def test_when_the_next_pass_starts(self):
        self.assertEqual(scan_overview.next_start_text(self.rest), "오늘 밤 22:00")
        # 새해 첫날이 금요일이다 - 12/31 (목) 22시부터 1/4 (월) 06시까지가 한 구간, 계정마다 한 바퀴
        for now, text in ((datetime(2027, 1, 1, 12, 0), "1/4(월) 22:00"), (datetime(2027, 1, 2, 12, 0), "모레 밤 22:00"),
                          (datetime(2027, 1, 3, 23, 0), "내일 밤 22:00"), (datetime(2027, 1, 4, 9, 0), "오늘 밤 22:00")):
            stretch = told(night_of(datetime(2026, 12, 31, 22, 0)), now, stored="2027-01-01T01:25:00", settings=HOLIDAYS)
            self.assertEqual((scan_overview.next_start_text(stretch), stretch.percent), (text, 100), now)
        self.assertEqual(scan_overview.next_start_text(told(night_of(), datetime(2026, 12, 30, 22, 1))), "")

    def test_a_long_weekend_says_why_the_next_pass_is_not_tonight(self):
        """신정 낮 - '오늘 밤도 돌 텐데 왜 월요일?' 이 그 자리에서 풀려야 한다."""

        stretch = told(night_of(datetime(2026, 12, 31, 22, 0)), datetime(2027, 1, 1, 12, 0), stored="2027-01-01T01:25:00",
                       settings=HOLIDAYS)
        self.assertEqual(scan_overview.scope_text(stretch), "지난 바퀴를 다 돌았습니다 - 휴일 구간에는 계정마다 한 바퀴만 돌아, "
                                                            "다음 바퀴는 1/4(월) 22:00 에 시작합니다.")
        self.assertEqual(scan_overview.night_label(stretch.nights[0], stretch.now), "1/4(월) 밤", "날짜를 두 번 적지 않는다")
        self.assertEqual(scan_overview.night_label(self.rest.nights[0], self.rest.now), "오늘 밤 · 12/30(수)")
        self.assertIn("오늘 밤 22:00 에 시작하는 다음 바퀴", scan_overview.scope_text(self.rest))
        self.assertEqual(scan_overview.scope_text(told(night_of(), datetime(2026, 12, 30, 22, 1), running=True)), "")

    def test_the_finish_is_the_next_passes(self):
        self.assertEqual(scan_overview.finish_text(self.rest), "12/31(목) 새벽 · 1밤")
        self.assertIn("계정 3 / 3 끝남", scan_overview.pass_counts_text(self.rest))

    def test_each_account_says_when_it_is_next(self):
        item = self.rest.accounts[2]
        self.assertEqual(scan_overview.next_text(item, self.rest), f"오늘 밤 · {item.order}번째")
        text, kind, note = scan_overview.home_chip(item, self.rest)
        self.assertEqual((text, kind, note), ("오늘 끝남", "done", f"오늘 밤 · {item.order}번째"))
        self.assertEqual(scan_overview.progress_text(item), "40 / 40")

    def test_the_diagnosis_code_says_nothing_is_left(self):
        """현장 진단의 `B` - 다 돈 아침에 '남음 9' 라 하면 밤이 모자란 것으로 읽힌다."""

        report = SimpleNamespace(codes=[], notes=[], code=lambda *parts: report.codes.append(parts), note=lambda text: None)
        lines = []
        config = SimpleNamespace(accounts=[SimpleNamespace(account_id=name, name=name, path=f"/u/{name}", enabled=True)
                                           for name in NAMES], settings=NIGHT)
        field_check.pass_lines(report, self.rest, config, lines)
        self.assertEqual(report.codes, [("B", 3, 0, 0, 0)])
        self.assertIn("이번 바퀴: 끝 3", lines[0])
        self.assertIn("다음 바퀴 오늘 밤 22:00", lines[0])


class RunNameTests(unittest.TestCase):
    """지난 실행을 부르는 말 (`run_history.run_name`) - 어젯밤이면 '지난밤', 그 전이면 날짜로."""

    def setUp(self):
        i18n.set_language("ko")
        self.addCleanup(i18n.set_language, "ko")

    def name(self, started, now, mode=night_story.MODE_NIGHT, running=False):
        return run_history.run_name(night_story.Story(
            run_id="r", mode=mode, status="completed", started=datetime.fromisoformat(started),
            ended=None if running else datetime.fromisoformat(started) + timedelta(hours=1)), datetime.fromisoformat(now))

    def test_the_first_night_of_a_holiday_is_last_night(self):
        for now, text in (("2027-01-01T09:00", "지난밤"), ("2027-01-01T23:00", "지난밤"), ("2027-01-02T09:00", "12/31(목) 밤"),
                          ("2027-01-04T21:00", "12/31(목) 밤")):
            self.assertEqual(self.name("2026-12-31T22:00", now, night_story.MODE_WEEKEND), text, now)

    def test_a_run_started_after_midnight_belongs_to_the_evening_before(self):
        self.assertEqual(self.name("2026-12-30T00:30", "2026-12-30T09:00"), "지난밤")
        self.assertEqual(self.name("2026-12-30T00:30", "2026-12-31T09:00"), "12/29(화) 밤")
        self.assertEqual(self.name("2026-12-30T22:00", "2026-12-30T23:50"), "지난밤", "방금 끝난 밤")

    def test_by_day(self):
        self.assertEqual(self.name("2026-12-30T14:00", "2026-12-31T09:00", night_story.MODE_DAY), "12/30(수) 낮")
        self.assertEqual(self.name("2026-12-30T21:00", "2026-12-31T09:00", night_story.MODE_DAY), "12/30(수) 낮")
        self.assertEqual(self.name("2026-12-26T15:00", "2026-12-28T09:00", night_story.MODE_WEEKEND), "12/26(토) 낮",
                         "휴일 낮에 다시 띄운 실행")

    def test_a_run_that_is_still_going(self):
        self.assertEqual(self.name("2026-12-30T22:00", "2026-12-30T23:00", running=True), "지금 도는 실행")


class RolloverTests(unittest.TestCase):
    """바퀴를 넘길 때 앞 바퀴의 시작도 남긴다 (`nightly_scan.advance_pass`) - 창이 다 돈 바퀴를 보이게."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data_dir = root / "data"
        self.config = config_module.load_config(self.data_dir)
        for name in NAMES:
            (root / name).mkdir()
            config_module.add_account(self.config, name, str(root / name), data_dir=self.data_dir)
        self.ids = [account.account_id for account in self.config.accounts]

    def finish(self, opened, generation):
        with scan_store.session(self.data_dir) as conn:
            for index, account_id in enumerate(self.ids):
                at = (opened + timedelta(minutes=40 * (index + 1))).astimezone(timezone.utc).isoformat()
                scan_store.mark_generation_completed(conn, account_id, generation, completed_at=at)
        nightly_scan.advance_pass(self.data_dir, self.config, now=opened + timedelta(hours=2, minutes=1))

    def meta(self, key):
        with scan_store.session(self.data_dir) as conn:
            return scan_store.get_meta(conn, key)

    def overview(self, now):
        snapshot = nightly_scan.get_status_snapshot(self.data_dir, self.config)
        return scan_overview.build(snapshot, self.config, now=now)

    def test_night_after_night(self):
        monday = datetime(2026, 12, 28, 22, 0)
        for generation in range(1, 4):
            opened = monday + timedelta(days=generation - 1)
            before = self.meta(nightly_scan.PASS_STARTED_KEY)
            self.finish(opened, generation)
            with self.subTest(night=generation):
                self.assertEqual(self.meta(nightly_scan.PASS_PREVIOUS_KEY), before)
                self.assertEqual(scan_overview.scan_window.local_time_of(self.meta(nightly_scan.PASS_STARTED_KEY)),
                                 opened + timedelta(hours=2, minutes=1), "첫 밤부터 - 한 밤에 모두 끝냈다")
                morning = self.overview(opened + timedelta(hours=12))
                self.assertEqual((morning.percent, states(morning)), (100, "DDD"))
                self.assertEqual(states(self.overview(opened + timedelta(days=1, minutes=1))), "www")

    def test_an_unfinished_pass_does_not_touch_the_previous_one(self):
        self.finish(datetime(2026, 12, 28, 22, 0), 1)
        kept = self.meta(nightly_scan.PASS_STARTED_KEY), self.meta(nightly_scan.PASS_PREVIOUS_KEY)
        with scan_store.session(self.data_dir) as conn:
            scan_store.mark_generation_completed(conn, self.ids[0], 2, completed_at="2026-12-29T14:00:00+00:00")
        nightly_scan.advance_pass(self.data_dir, self.config, now=datetime(2026, 12, 30, 6, 0))
        self.assertEqual((self.meta(nightly_scan.PASS_STARTED_KEY), self.meta(nightly_scan.PASS_PREVIOUS_KEY)), kept)

    def test_other_windows_read_it_from_the_status_file(self):
        """창은 스캔 DB 가 아니라 `view/scan.json` 을 읽는다 (`scan_view`)."""

        from smvwp import scan_view

        self.finish(datetime(2026, 12, 28, 22, 0), 1)
        self.finish(datetime(2026, 12, 29, 22, 0), 2)
        scan_view.write(self.data_dir, self.config)
        snapshot = scan_view.read(self.data_dir, self.config)
        self.assertIsNotNone(snapshot.pass_previous_at)
        self.assertEqual(snapshot.pass_previous_at, self.meta(nightly_scan.PASS_PREVIOUS_KEY))


class NightPartTests(unittest.TestCase):
    """지난밤 표의 '이 바퀴' - 그 밤에 재던 바퀴를 얼마나 왔고 그 밤의 몫이 얼마인가 (`night_story.pace`)."""

    def block(self, outcome=night_story.OUT_DONE, reason=scan_order.REASON_AGE, minutes=60):
        return night_story.Block("a", "a", "project", reason, False, 0, 0, "v", "done", OPENED,
                                 OPENED + timedelta(minutes=minutes), outcome=outcome, done_dirs=40)

    def pace(self, block, last, share=0.0, full=3600.0, left=3600.0):
        return night_story.pace(block, 40, 0, 8, full_seconds=full, left_seconds=left, share=share,
                                last_completed_at=last)

    def test_a_pass_finished_that_night_is_all_of_it(self):
        # 바퀴가 넘어가 현황에서는 0% 인 계정이다 - 지난 바퀴에 든 시간보다 조금 짧게 끝났어도 다 그 밤에 쟀다
        pace = self.pace(self.block(minutes=55), OPENED + timedelta(minutes=55))
        self.assertEqual((pace.share, pace.tonight_fraction, pace.nights_left, pace.done), (1.0, 1.0, 0, 40))

    def test_a_pass_finished_that_night_after_other_nights(self):
        pace = self.pace(self.block(reason=scan_order.REASON_RESUME, minutes=6), OPENED + timedelta(minutes=6))
        self.assertEqual(pace.share, 1.0)
        self.assertAlmostEqual(pace.tonight_fraction, 0.1)
        long = self.pace(self.block(reason=scan_order.REASON_RESUME, minutes=80), OPENED + timedelta(minutes=80))
        self.assertLess(long.tonight_fraction, 1.0, "앞 밤들에 잰 몫이 있다")

    def test_a_pass_finished_later_by_another_run(self):
        pace = self.pace(self.block(outcome=night_story.OUT_CARRY, minutes=30), OPENED + timedelta(hours=16))
        self.assertEqual((pace.share, pace.nights_left), (1.0, 0))
        self.assertAlmostEqual(pace.tonight_fraction, 0.5)

    def test_a_pass_still_going(self):
        pace = self.pace(self.block(outcome=night_story.OUT_CARRY, minutes=30), OPENED - timedelta(hours=20), share=0.7,
                         left=1080.0)
        self.assertEqual((pace.share, pace.nights_left), (0.7, 1))
        self.assertAlmostEqual(pace.tonight_fraction, 0.5)


def _probe():
    from tests.test_gui_smoke import _app

    return _app()


class PageTests(unittest.TestCase):
    """현황 쪽 - 다 돈 다음 날."""

    def setUp(self):
        _probe()
        i18n.set_language("ko")
        self.addCleanup(i18n.set_language, "ko")
        from smvwp.gui.overview_page import OverviewPage

        self.page = OverviewPage()
        self.addCleanup(self.page.deleteLater)
        self.page.resize(1400, 1000)

    def story(self, running=False, mode=night_story.MODE_NIGHT, **changes):
        blocks = []
        for index, item in enumerate(night_of()):
            end = OPENED + timedelta(minutes=(40, 110, 204)[index])
            block = night_story.Block(item.account_id, item.account_name, "project", scan_order.REASON_AGE, False, 0,
                                      index, "v", "done", OPENED, end, outcome=night_story.OUT_DONE, done_dirs=40,
                                      position=index)
            block.hours = [(OPENED, 40, 1024)]
            blocks.append(block)
        for name, value in changes.items():
            setattr(blocks[0], name, value)
        return night_story.Story(run_id="r", mode=mode, status="running" if running else "completed", started=OPENED,
                                 ended=None if running else ENDED, parallel=7,
                                 now=OPENED + timedelta(hours=1) if running else ENDED, blocks=blocks)

    def bars(self):
        from smvwp.gui import overview_page as module

        table = self.page.night_table
        return [table.cellWidget(row, module.N_PASS) for row in range(table.rowCount())]

    def test_the_night_that_finished_everything_says_so_all_day(self):
        for now in (datetime(2026, 12, 30, 10, 0), datetime(2026, 12, 30, 21, 59), datetime(2026, 12, 30, 22, 5)):
            with self.subTest(now=now):
                self.page.show_overview(told(night_of(), now), NIGHT)
                self.page.show_night(self.story())
                self.assertEqual([bar.text for bar in self.bars()], ["100% · 지난밤 +100%"] * 3)
                self.assertEqual([(bar.before, bar.tonight) for bar in self.bars()], [(0.0, 1.0)] * 3)
                self.assertNotIn("이 밤", self.bars()[0].toolTip())

    def test_the_words_follow_the_run(self):
        self.page.show_overview(told(night_of(), datetime(2026, 12, 30, 10, 0)), NIGHT)
        self.page.show_night(self.story(mode=night_story.MODE_WEEKEND))
        self.assertEqual((self.page.night_title.text(), self.bars()[0].text), ("지난밤 - 계정마다", "100% · 지난밤 +100%"))
        self.page.show_overview(told(night_of(), datetime(2026, 12, 31, 10, 0)), NIGHT)
        self.assertEqual((self.page.night_title.text(), self.bars()[0].text),
                         ("12/29(화) 밤 - 계정마다", "100% · 12/29(화) 밤 +100%"))
        entries = night_of(OPENED - timedelta(days=1))
        entries[0].baseline_done, entries[0].baseline_total = 10, 40
        entries[0].spent_seconds, entries[0].eta_seconds = 600.0, 1800.0
        self.page.show_overview(told(entries, OPENED + timedelta(minutes=10), stored="2026-12-29T01:25:00", running=True),
                                NIGHT)
        self.page.show_night(self.story(running=True, outcome=night_story.OUT_RUNNING, ended=None))
        self.assertEqual(self.bars()[0].text, "25% · 지금까지 +25%")

    def test_the_text_fits_its_bar(self):
        self.page.show_overview(told(night_of(), datetime(2026, 12, 30, 10, 0)), NIGHT)
        for language in ("ko", "en"):
            i18n.set_language(language)
            self.page.retranslate()
            self.page.show_overview(told(night_of(), datetime(2026, 12, 31, 10, 0)), NIGHT)      # 날짜로 부르면 가장 길다
            self.page.show_night(self.story(mode=night_story.MODE_WEEKEND))
            self.page.show()
            _probe().processEvents()
            for bar in self.bars():
                self.assertGreaterEqual(bar.width(), bar.fontMetrics().horizontalAdvance(bar.text), language)

    def test_the_top_card_speaks_of_the_next_pass(self):
        rest = told(night_of(), datetime(2026, 12, 30, 10, 0))
        self.page.show_overview(rest, NIGHT)
        self.assertEqual(self.page.pass_percent.text(), "100%")
        caption, value = self.page.pass_stats["finish"]
        self.assertEqual((caption.text(), value.text()), ("다음 바퀴 완료 예상 · 오늘 밤 22:00 시작", "12/31(목) 새벽 · 1밤"))
        self.assertIn("오늘 밤 22:00 에 시작하는 다음 바퀴", self.page.schedule_scope.text())
        self.assertFalse(self.page.schedule_scope.isHidden())
        self.page.retranslate()
        self.assertEqual(self.page.pass_stats["finish"][0].text(), "다음 바퀴 완료 예상 · 오늘 밤 22:00 시작")
        # 밤이 열리면 다시 이번 바퀴
        self.page.show_overview(told(night_of(), datetime(2026, 12, 30, 22, 1), running=True), NIGHT)
        self.assertEqual(self.page.pass_stats["finish"][0].text(), "완료 예상")
        self.assertTrue(self.page.schedule_scope.isHidden())

    def test_the_forecast_does_not_sound_like_the_past(self):
        """완료 일정의 '끝남' · '9개 끝' 은 아직 오지 않은 밤의 것이다."""

        rest = told(night_of(), datetime(2026, 12, 30, 10, 0))
        chips = [text for text, _kind, _tip in scan_overview.night_chips(rest.nights[0])]
        self.assertEqual(chips, ["3개 끝낼 예정"])
        self.assertEqual(scan_overview.slot_chip(rest.nights[0].slots[0])[0], "끝낼 예정")

    def test_the_side_menu_says_when_the_next_pass_starts(self):
        from smvwp.gui.shell import ScanStatusCard

        card = ScanStatusCard()
        self.addCleanup(card.deleteLater)
        banner = SimpleNamespace(running=False)
        card.show_state(told(night_of(), datetime(2026, 12, 30, 10, 0)), banner, 22)
        self.assertEqual((card.title.text(), card.caption.text(), card.clock.text()),
                         ("다음 바퀴 오늘 밤 22:00", "계정 3 / 3 끝남", "100%"))
        half = night_of()
        half[0].last_completed_at = "2026-12-20T03:00:00"
        card.show_state(told(half, datetime(2026, 12, 31, 10, 0), stored="2026-12-29T02:00:00", previous=None), banner, 22)
        self.assertEqual(card.title.text(), "밤 스캔 22:00 시작")

    def test_the_home_tile_says_when_the_next_pass_starts(self):
        """'끝남 9 · 하는 중 0 · 대기 0 · 못 봄 0' 보다 다음 바퀴가 언제인지가 낫다."""

        from smvwp.gui.main_window import MainWindow
        from smvwp.qt.QtWidgets import QLabel

        label = QLabel()
        self.addCleanup(label.deleteLater)
        window = SimpleNamespace(tiles={"scan": SimpleNamespace(detail=label)}, _scan_banner=None,
                                 _overview=told(night_of(), datetime(2026, 12, 30, 10, 0)))
        MainWindow._show_scan_tile_detail(window)
        self.assertEqual(label.text(), "다음 바퀴 오늘 밤 22:00")
        window._overview = told(night_of(), datetime(2026, 12, 30, 22, 1), running=True)
        MainWindow._show_scan_tile_detail(window)
        self.assertEqual(label.text(), "끝남 0 · 하는 중 0 · 대기 3 · 못 봄 0")

    def test_one_day_of_backup_time_is_told_in_passes(self):
        """바뀐 폴더만 보는 백업은 하루에 열다섯 바퀴도 돈다 - '한 바퀴의 1503%' 는 읽히지 않는다."""

        self.assertEqual(daily_pass.backup_text(0.62), "하루에 한 바퀴의 62%")
        self.assertEqual(daily_pass.backup_text(1.4), "하루에 한 바퀴의 140%")
        self.assertEqual(daily_pass.backup_text(15.03), "하루에 15바퀴 몫")


if __name__ == "__main__":
    unittest.main()
