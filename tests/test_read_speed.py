"""파일 몇 개를 · 분당 몇 개씩 · 어느 세기로 · 그 세기에서 기대한 만큼 읽었나 (`read_speed`, 2026-12-31).

사용자: "그럼 결과 쪽에서 보여 줄 때도 파일이 몇 개고 분당 몇 개의 파일을 현재 어느 세기로 그 정도 속도가 나오는지, 기대되는
속도로 읽었는지도 볼 수 있겠네".

- 순회가 센 파일 수가 결과를 옮기다 빠져, 12-18 부터 현황의 '빠르기' 가 실기에서 늘 비어 있었다 (`items` 가 0).
- 기대는 부하 시험에서 - 같은 세기로 걸었을 때 계정 하나의 몫.
- 안전장치로 선 동안은 읽는 시간이 아니다. 세운 계정이 '느린 계정' 으로 보이면 안 된다.
"""

from __future__ import annotations

import itertools
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import config as config_module
from smvwp import (
    detail_scan, error_report, feedback, i18n, loadguard, loadtest, loadwatch, night_story, night_view, nightly_scan,
    read_speed, scan_order, scan_store, walker,
)
from smvwp.scan_store import run_accounts as journal

NIGHT = datetime(2026, 12, 29, 22, 0)      # 화요일 밤 (현지 시각)


def _iso(local: datetime) -> str:
    return local.astimezone(timezone.utc).isoformat()


def _step(lanes: int, workers: int, rate, files=900, items=1000, **more) -> loadtest.StepResult:
    return loadtest.StepResult(key=f"{lanes}x{workers}", lanes=lanes, workers=workers, rate=rate, files=files,
                               items=items, seconds=30.0, **more)


def _test(*steps, at="2026-12-18T13:00:00+00:00", host="vwp01") -> loadtest.TestResult:
    return loadtest.TestResult(started_at=at, host=host, steps=list(steps))


# 실기 T1218.1 의 꼴 - 계정 하나의 몫은 1x16 에서 23,800 · 7x16 에서 17,500
REAL = _test(_step(0, 0, None), _step(1, 2, 3_600.0), _step(1, 16, 23_800.0), _step(4, 16, 89_600.0),
             _step(7, 8, 98_000.0), _step(7, 16, 122_500.0))


class CurveTests(unittest.TestCase):
    """세기 -> 계정 하나의 초당 항목."""

    def setUp(self):
        self.curve = read_speed.Curve.of(REAL)

    def test_a_measured_strength_is_shared_by_its_lanes(self):
        self.assertEqual(self.curve.per_account(1, 16), 23_800.0)
        self.assertEqual(self.curve.per_account(7, 16), 17_500.0)

    def test_between_two_lane_counts(self):
        """계정 셋만 함께 돌면 하나의 몫은 7x16 때보다 크다."""

        self.assertEqual(self.curve.per_account(4, 16), 22_400.0)
        self.assertAlmostEqual(self.curve.per_account(3, 16), 23_800.0 - (23_800.0 - 22_400.0) * 2 / 3)

    def test_more_lanes_than_ever_tested_is_the_last_known(self):
        self.assertEqual(self.curve.per_account(9, 16), 17_500.0)

    def test_threads_that_were_not_tested(self):
        """안전장치는 7x16 을 1x4 로도 낮춘다 - 시험한 2 와 16 사이에서."""

        # 2스레드 3,600 과 8스레드 14,000 (7x8 에서 하나의 몫) 의 한가운데 - 갑절마다 같은 비로
        self.assertAlmostEqual(self.curve.per_account(1, 4), 3_600.0 * (14_000.0 / 3_600.0) ** 0.5)
        self.assertEqual(self.curve.per_account(1, 1), 1_800.0, "가장 적게 시험한 것보다 적으면 스레드 수만큼")
        self.assertEqual(self.curve.per_account(7, 32), 17_500.0, "가장 많이 시험한 것보다 많으면 그대로")

    def test_steps_that_did_not_finish_do_not_count(self):
        curve = read_speed.Curve.of(_test(
            _step(1, 16, 20_000.0), _step(4, 16, 4_000.0, cut=True), _step(7, 16, 7_000.0, braked=True),
            _step(2, 16, None)))
        self.assertEqual(curve.per_account(7, 16), 20_000.0)

    def test_nothing_measured_is_no_curve(self):
        self.assertIsNone(read_speed.Curve.of(_test(_step(0, 0, None))))
        self.assertIsNone(read_speed.Curve.of(None))

    def test_the_test_of_the_machine_that_scanned(self):
        """장비마다 빠르기가 다르다 - 그 밤을 돈 장비의 시험을 먼저, 없으면 가장 새것을."""

        other = _test(_step(1, 16, 9_000.0), at="2026-12-28T13:00:00+00:00", host="vwp02")
        self.assertEqual(read_speed.curve_for([other, REAL], "vwp01").per_account(1, 16), 23_800.0)
        self.assertEqual(read_speed.curve_for([REAL, other], "vwp09").per_account(1, 16), 9_000.0)
        self.assertEqual(read_speed.curve_for([REAL, other], "").host, "vwp02")
        self.assertIsNone(read_speed.curve_for([], "vwp01"))

    def test_results_of_every_machine_are_read_newest_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            self.assertEqual(loadtest.load_all(data_dir), [])
            before = loadtest.stamp(data_dir)
            loadtest.save(data_dir, REAL)
            loadtest.save(data_dir, _test(_step(1, 16, 9_000.0), at="2026-12-28T13:00:00+00:00", host="vwp02"))
            (data_dir / "logs" / "loadtest-broken.json").write_text("{", encoding="utf-8")
            self.assertEqual([item.host for item in loadtest.load_all(data_dir)], ["vwp02", "vwp01"])
            self.assertNotEqual(loadtest.stamp(data_dir), before, "새 시험이 나오면 화면이 다시 셈한다")


def _event(kind: str, at: datetime, **more) -> dict:
    when = at.astimezone()
    return {"kind": kind, "_at": when, "at": when.isoformat(), "run_id": "r1", "mode": "night", "host": "vwp01",
            "top": "7x16", **more}


class LevelsTests(unittest.TestCase):
    """안전장치 기록에서 '그때의 세기' 를 때마다 - `usage` 와 같은 셈을 때로 펼친 것."""

    def test_the_night_in_pieces(self):
        hour = timedelta(hours=1)
        events = [_event(loadguard.KIND_HOLD, NIGHT + hour, level="7x16"),
                  _event(loadguard.KIND_DOWN, NIGHT + 2 * hour, **{"from": "7x16", "to": "4x16"}),
                  _event(loadguard.KIND_UP, NIGHT + 5 * hour, **{"from": "4x16", "to": "7x16"})]
        start, end = NIGHT.astimezone(), (NIGHT + 8 * hour).astimezone()
        top, pieces = loadguard.levels(events, "r1", start, end)
        self.assertEqual(top, "7x16")
        self.assertEqual([(int((until - since).total_seconds() // 3600), level) for since, until, level in pieces],
                         [(1, "7x16"), (1, loadguard.HELD), (3, "4x16"), (3, "7x16")])
        used = loadguard.usage(events, "r1", start, end)
        self.assertEqual(used.seconds, {"7x16": 4 * 3600.0, loadguard.HELD: 3600.0, "4x16": 3 * 3600.0})

    def test_without_events_the_whole_time_is_the_strength_that_was_set(self):
        start = NIGHT.astimezone()
        self.assertEqual(loadguard.levels([], "r1", start, start + timedelta(hours=1), top="1x16"),
                         ("1x16", [(start, start + timedelta(hours=1), "1x16")]))


def _block(name: str, started=None, ended=None, outcome=night_story.OUT_DONE, position=0, share="project", **more):
    return night_story.Block(account_id=name, name=name, share=share, reason=scan_order.REASON_AGE, deferred=False,
                             phase=0, lane=0, volume="v", status="", started=started, ended=ended, outcome=outcome,
                             position=position, **more)


def _story(*blocks, ended=NIGHT + timedelta(hours=8), now=None) -> night_story.Story:
    return night_story.Story(run_id="r1", mode=night_story.MODE_NIGHT, status="completed" if ended else "running",
                             started=NIGHT, ended=ended, now=now or ended, parallel=7, blocks=list(blocks))


MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)


class SpeedTests(unittest.TestCase):
    """계정 하나가 그 실행에서 얼마나 빨리 읽었나."""

    def tell(self, story, events=(), test=REAL, top="7x16", found=None):
        read_speed.add(story, list(events), [test] if test else [], top=top, found=found or {})
        return {block.name: block.speed for block in story.blocks}

    def test_files_per_minute_at_which_strength_and_as_expected(self):
        """7x16 인데 이 계정 하나만 돌았다 - 견줄 것은 1x16 의 빠르기다."""

        story = _story(_block("a", NIGHT, NIGHT + HOUR, items=66_000_000, files=60_000_000, walk_seconds=3300.0,
                              held_seconds=0.0))
        speed = self.tell(story)["a"]
        self.assertEqual((speed.files, speed.folders), (60_000_000, 6_000_000))
        self.assertAlmostEqual(speed.per_minute, 60_000_000 / 55)
        self.assertEqual((speed.level, speed.top, speed.strengths), ("7x16", "7x16", {"1x16": 3600.0}))
        self.assertEqual(speed.together, 1.0)
        self.assertEqual(speed.expected, 23_800.0)
        self.assertAlmostEqual(speed.ratio, 20_000 / 23_800)
        self.assertEqual(speed.verdict, read_speed.GOOD)
        # 화면의 막대 · % · '기대 분당' 은 서로 맞아야 한다
        self.assertAlmostEqual(speed.expected_per_minute * speed.ratio, speed.per_minute)
        self.assertEqual((speed.tested, speed.test_host), ("2026-12-18T13:00:00+00:00", "vwp01"))

    def test_seven_together_are_each_slower_and_that_is_as_expected(self):
        blocks = [_block(f"a{i}", NIGHT, NIGHT + HOUR, position=i, items=60_000_000, files=55_000_000,
                         walk_seconds=3600.0, held_seconds=0.0) for i in range(7)]
        speed = self.tell(_story(*blocks))["a3"]
        self.assertEqual((speed.strengths, speed.together), ({"7x16": 3600.0}, 7.0))
        self.assertEqual(speed.expected, 17_500.0)
        self.assertEqual(speed.verdict, read_speed.GOOD)

    def test_slow_and_much_too_slow(self):
        for rate, verdict in ((0.72, read_speed.GOOD), (0.55, read_speed.SLOW), (0.3, read_speed.CRAWL),
                              (1.3, read_speed.FAST)):
            items = int(23_800 * rate * 3600)
            story = _story(_block("a", NIGHT, NIGHT + HOUR, items=items, files=items, walk_seconds=3600.0,
                                  held_seconds=0.0))
            with self.subTest(rate=rate):
                self.assertEqual(self.tell(story)["a"].verdict, verdict)

    def test_a_lowered_strength_lowers_what_is_expected(self):
        """안전장치가 7x16 을 1x4 로 낮춘 밤 - 느린 것이 아니라 그 세기의 빠르기다."""

        events = [_event(loadguard.KIND_DOWN, NIGHT, **{"from": "7x16", "to": "1x4"})]
        items = int(6_500 * 3600)
        story = _story(_block("a", NIGHT, NIGHT + HOUR, items=items, files=items, walk_seconds=3600.0,
                              held_seconds=0.0))
        speed = self.tell(story, events)["a"]
        self.assertEqual((speed.level, speed.top), ("1x4", "7x16"))
        self.assertTrue(speed.lowered)
        self.assertEqual(speed.verdict, read_speed.GOOD)

    def test_the_time_parked_by_the_guard_is_not_reading_time(self):
        """한 갈래만 허용하면 먼저 시작한 계정이 읽고 나머지는 선다."""

        events = [_event(loadguard.KIND_DOWN, NIGHT + HOUR, **{"from": "7x16", "to": "1x16"})]
        first = _block("a", NIGHT, NIGHT + 2 * HOUR, position=0, items=1, files=1, walk_seconds=7200.0,
                       held_seconds=0.0)
        second = _block("b", NIGHT + 5 * MINUTE, NIGHT + 3 * HOUR, position=1, items=1, files=1,
                        walk_seconds=6900.0, held_seconds=3600.0)
        speeds = self.tell(_story(first, second), events)
        self.assertEqual(speeds["a"].strengths, {"1x16": 3900.0, "2x16": 3300.0})
        self.assertEqual(speeds["b"].strengths, {"2x16": 3300.0, "1x16": 3600.0})
        self.assertEqual((speeds["a"].held, speeds["b"].held), (0.0, 3600.0))
        self.assertEqual(speeds["b"].seconds, 6900.0)

    def test_accounts_started_together_stand_in_the_order_they_were_handed_out(self):
        """갈래 프로세스가 뜨는 몇 초 차이로 시작 시각이 뒤바뀐다 - 차례는 내준 순서다."""

        events = [_event(loadguard.KIND_DOWN, NIGHT + MINUTE, **{"from": "7x16", "to": "1x16"})]
        first = _block("a", NIGHT + timedelta(seconds=4), NIGHT + HOUR, position=0)
        second = _block("b", NIGHT + timedelta(seconds=1), NIGHT + HOUR, position=1)
        speeds = self.tell(_story(second, first), events)
        self.assertLess(speeds["a"].held, 1.0)
        self.assertGreater(speeds["b"].held, 3500.0)

    def test_an_old_night_is_told_from_the_results_it_left(self):
        """판 .30.2 까지의 줄 - 파일 수가 없고(0), 걸은 시간에 선 동안이 들어 있다."""

        events = [_event(loadguard.KIND_HOLD, NIGHT + 10 * MINUTE, level="7x16"),
                  _event(loadguard.KIND_SAME, NIGHT + 40 * MINUTE, level="7x16")]
        story = _story(_block("a", NIGHT, NIGHT + HOUR, items=0, walk_seconds=3480.0, save_seconds=60.0,
                              wait_seconds=0.0))
        found = {"a": read_speed.Found(files=32_400_000, last=NIGHT + HOUR)}
        speed = self.tell(story, events, found=found)["a"]
        self.assertTrue(speed.rough)
        self.assertEqual(speed.files, 32_400_000)
        self.assertEqual(speed.held, 1800.0)
        # 선 30분 가운데 1분은 '그 밖' 에 있었을 수 있다 - 걸은 시간에서 29분을 뺀다
        self.assertEqual(speed.seconds, 3480.0 - 1740.0)
        # 폴더 수를 모르니 파일끼리 견준다 (시험의 파일 몫 90%)
        self.assertAlmostEqual(speed.ratio, 32_400_000 / 1740.0 / (23_800 * 0.9))

    def test_a_running_account_is_told_up_to_the_last_finished_folder(self):
        story = _story(_block("a", NIGHT, None, outcome=night_story.OUT_RUNNING), ended=None,
                       now=NIGHT + 2 * HOUR)
        found = {"a": read_speed.Found(files=77_000_000, last=NIGHT + HOUR)}
        speed = self.tell(story, found=found)["a"]
        self.assertTrue(speed.so_far)
        self.assertEqual(speed.seconds, 3600.0, "끝낸 폴더까지의 시간 - 지금 읽는 폴더의 파일은 아직 모른다")
        self.assertEqual(speed.verdict, read_speed.GOOD)
        nothing = self.tell(_story(_block("a", NIGHT, None, outcome=night_story.OUT_RUNNING), ended=None,
                                   now=NIGHT + 5 * MINUTE))["a"]
        self.assertIsNone(nothing.per_minute)
        self.assertEqual((nothing.verdict, nothing.level), ("", "7x16"), "아직 빠르기는 몰라도 세기는 안다")

    def test_a_backup_that_kept_its_folders_is_not_judged(self):
        """바뀌지 않은 폴더는 다시 읽지 않는다 - 부하 시험과 견줄 빠르기가 아니다. 읽지 않은 파일을 분당에 넣으면 안 된다
        (2026-12-31 사용자 "백업 계정은 바뀐 폴더만 잰 건데 분당 파일 기대 대비는 이게 맞나 싶음, 지나치게 높음")."""

        block = _block("b", NIGHT, NIGHT + HOUR, share="backup", items=90_000_000, files=80_000_000,
                       kept_files=74_000_000, walk_seconds=3600.0, held_seconds=0.0)
        speed = self.tell(_story(block))["b"]
        self.assertEqual((speed.verdict, speed.kept, speed.read), (read_speed.KEPT, 74_000_000, 6_000_000))
        self.assertEqual((speed.per_minute, speed.ratio), (100_000.0, None), "읽은 600만개만 - 예전에는 133만개")
        self.assertEqual(speed.folders_per_minute, 10_000_000 / 60, "들인 시간은 폴더마다 바뀌었나 묻는 데")
        first = _block("b", NIGHT, NIGHT + HOUR, share="backup", items=70_000_000, files=66_000_000,
                       kept_files=0, walk_seconds=3600.0, held_seconds=0.0)
        self.assertEqual(self.tell(_story(first))["b"].verdict, read_speed.GOOD, "첫 바퀴는 다 읽는다")
        old = _block("b", NIGHT, NIGHT + HOUR, share="backup", items=0, walk_seconds=3600.0)
        speed = self.tell(_story(old), found={"b": read_speed.Found(files=9_000_000, last=NIGHT + HOUR)})["b"]
        self.assertEqual(speed.verdict, read_speed.KEPT, "옛 줄은 얼마나 읽었는지 모른다")
        self.assertEqual((speed.read, speed.per_minute, speed.count, speed.known), (None, None, 9_000_000, True),
                         "모르는 것을 분당 몇 개라 하지 않는다")

    def test_a_backup_with_a_few_kept_folders_is_judged_by_what_it_read(self):
        """열에 하나를 기억에서 꺼낸 백업 - 그 몫만큼 빠르게 보이면 안 된다."""

        block = _block("b", NIGHT, NIGHT + HOUR, share="backup", items=70_000_000, files=66_000_000,
                       kept_files=6_000_000, walk_seconds=3600.0, held_seconds=0.0)
        speed = self.tell(_story(block))["b"]
        self.assertEqual((speed.verdict, speed.per_minute), (read_speed.GOOD, 1_000_000.0))
        self.assertAlmostEqual(speed.ratio, 64_000_000 / 3600 / 23_800, msg="읽은 6천만 + 폴더 4백만")
        # 하나도 안 바뀐 밤
        still = _block("b", NIGHT, NIGHT + HOUR, share="backup", items=70_000_000, files=66_000_000,
                       kept_files=66_000_000, walk_seconds=600.0, held_seconds=0.0)
        speed = self.tell(_story(still))["b"]
        self.assertEqual((speed.read, speed.per_minute, speed.folders_per_minute), (0, 0.0, 400_000.0))

    def test_no_verdict_without_a_test_or_on_a_blink(self):
        whole = _block("a", NIGHT, NIGHT + HOUR, items=1_000_000, files=900_000, walk_seconds=3600.0,
                       held_seconds=0.0)
        speed = self.tell(_story(whole), test=None)["a"]
        self.assertEqual((speed.verdict, speed.ratio), (read_speed.NO_TEST, None))
        self.assertEqual(speed.per_minute, 15_000.0, "빠르기는 그래도 말한다")
        blink = _block("a", NIGHT, NIGHT + MINUTE, items=1_000, files=900, walk_seconds=20.0, held_seconds=0.0)
        self.assertEqual(self.tell(_story(blink))["a"].verdict, read_speed.SHORT)

    def test_an_account_that_did_not_run_has_no_speed(self):
        story = _story(_block("a", outcome=night_story.OUT_NOT_REACHED))
        self.assertIsNone(self.tell(story)["a"])

    def test_nobody_wrote_down_the_strength(self):
        """판 .24.1 앞의 실행 - 세기를 남기지 않았고 안전장치 기록도 없다."""

        block = _block("a", NIGHT, NIGHT + HOUR, items=66_000_000, files=60_000_000, walk_seconds=3600.0)
        speed = self.tell(_story(block), top="")["a"]
        self.assertEqual((speed.level, speed.ratio, speed.verdict), ("", None, read_speed.NO_LEVEL))
        self.assertEqual(speed.per_minute, 1_000_000.0)

    def test_an_account_that_is_always_this_slow(self):
        """늘 이쯤이면 그 계정의 폴더 모양 탓이다 - 오늘 밤 무슨 일이 난 것이 아니다."""

        def night(run_id: str, ratio: float):
            items = int(23_800 * ratio * 3600)
            story = _story(_block("a", NIGHT, NIGHT + HOUR, items=items, files=items, walk_seconds=3600.0,
                                  held_seconds=0.0))
            story.run_id = run_id
            self.tell(story)
            return story

        nights = [night("r1", 0.5), night("r2", 0.52), night("r3", 0.46)]
        read_speed.compare(nights)
        self.assertEqual(nights[0].blocks[0].speed.verdict, read_speed.USUAL)
        self.assertAlmostEqual(nights[0].blocks[0].speed.usual, 0.49, places=2)
        dropped = [night("r1", 0.3), night("r2", 0.9), night("r3", 0.95)]
        read_speed.compare(dropped)
        self.assertEqual(dropped[0].blocks[0].speed.verdict, read_speed.CRAWL, "평소보다 느려졌다")
        once = [night("r1", 0.5), night("r2", 0.5)]
        read_speed.compare(once)
        self.assertEqual(once[0].blocks[0].speed.verdict, read_speed.SLOW, "하룻밤으로 '늘' 이라 하지 않는다")

    def test_big_flat_folders_are_named_as_a_likely_reason(self):
        """폴더 하나는 한 스레드가 읽는다 - 파일이 수만 개씩 든 폴더뿐이면 열여섯이 나눌 일이 없다."""

        flat = _block("a", NIGHT, NIGHT + HOUR, items=12_000_100, files=12_000_000, walk_seconds=3600.0,
                      held_seconds=0.0)
        self.assertTrue(self.tell(_story(flat))["a"].flat)
        usual = _block("a", NIGHT, NIGHT + HOUR, items=13_000_000, files=12_000_000, walk_seconds=3600.0,
                       held_seconds=0.0)
        self.assertFalse(self.tell(_story(usual))["a"].flat)


def _speed(files=60_000_000, seconds=3600.0, ratio=0.9, level="7x16", **more) -> read_speed.Speed:
    told = dict(files=files, folders=files // 10, kept=0, measured=files, seconds=seconds, level=level, level_share=1.0,
                top="7x16", strengths={"3x16": seconds}, together=3.0, expected=20_000.0, ratio=ratio,
                tested="2026-12-18T13:00:00+00:00", test_host="vwp01")
    told.update(more)
    return read_speed.Speed(**told)


class JoinedTests(unittest.TestCase):
    """한 밤에 두 실행이 나눠 잰 계정 하나 - 파일과 시간은 더하고 기대는 읽은 양으로 고른다."""

    def test_two_runs_of_one_night(self):
        # 앞은 기대의 90% (6천만), 뒤는 45% 로 (천만) - 기대한 양은 6,667만 + 2,222만
        whole = read_speed.joined([_speed(ratio=0.9), None, _speed(
            10_000_000, 1200.0, 0.45, level="4x16", held=300.0, strengths={"1x16": 1200.0}, together=1.0)])
        self.assertEqual((whole.count, whole.seconds, whole.held), (70_000_000, 4800.0, 300.0))
        self.assertAlmostEqual(whole.ratio, 70 / (60 / 0.9 + 10 / 0.45))
        self.assertAlmostEqual(whole.per_minute, 70_000_000 / 80)
        self.assertEqual((whole.level, whole.strengths), ("7x16", {"3x16": 3600.0, "1x16": 1200.0}), "더 오래 돈 쪽의 세기")
        self.assertAlmostEqual(whole.together, 2.5)

    def test_one_run_is_itself(self):
        only = _speed()
        self.assertIs(read_speed.joined([None, only]), only)
        self.assertIsNone(read_speed.joined([None]))
        self.assertIsNone(read_speed.joined([]))

    def test_two_runs_of_a_backup(self):
        """읽은 것은 읽은 것끼리, 폴더는 폴더끼리 더한다."""

        kept = _speed(ratio=None, kept=57_000_000, note=read_speed.KEPT)
        whole = read_speed.joined([kept, kept])
        self.assertEqual((whole.read, whole.per_minute, whole.note), (6_000_000, 50_000.0, read_speed.KEPT))
        self.assertEqual(whole.folders_per_minute, 100_000.0)
        # 하나는 다 읽었고 하나는 폴더만 봤다 - 합쳐서 반을 읽지 않았으니 견주지 않는다
        whole = read_speed.joined([_speed(ratio=0.9), kept])
        self.assertEqual((whole.verdict, whole.ratio, whole.read), (read_speed.KEPT, None, 63_000_000))
        # 하나가 몇 개를 읽었는지 모르는 옛 기록이면 합도 모른다
        unknown = _speed(ratio=None, kept=None, folders=None, note=read_speed.KEPT, rough=True)
        for pair in ([unknown, kept], [_speed(ratio=0.9), unknown]):
            whole = read_speed.joined(pair)
            self.assertEqual((whole.read, whole.per_minute, whole.verdict), (None, None, read_speed.KEPT))
            self.assertEqual(whole.count, 120_000_000)

    def test_a_run_that_could_not_be_compared_does_not_spoil_the_other(self):
        whole = read_speed.joined([_speed(ratio=0.8), _speed(1000, 20.0, None, note=read_speed.SHORT)])
        self.assertEqual((whole.count, whole.note), (60_001_000, ""))
        self.assertAlmostEqual(whole.ratio, 0.8)
        neither = read_speed.joined([_speed(ratio=None, note=read_speed.NO_TEST),
                                     _speed(1000, 20.0, None, note=read_speed.SHORT)])
        self.assertEqual((neither.ratio, neither.verdict), (None, read_speed.NO_TEST))


class TextTests(unittest.TestCase):
    """화면이 쓰는 글 - 지난밤 표 · 요약 · 최근 7일 · 도는 스캔 · 오류 보고가 같은 말을 쓴다."""

    def setUp(self):
        i18n.set_language("ko")
        self.addCleanup(i18n.set_language, "ko")

    def test_one_line(self):
        speed = _speed(ratio=0.93)
        self.assertEqual((read_speed.files_text(speed), read_speed.rate_text(speed)), ("6,000만", "분당 100만개"))
        self.assertEqual(read_speed.verdict_chip(speed), ("기대만큼 93%", "tier_normal"))
        self.assertEqual(read_speed.percent_chip(speed), ("93%", "tier_normal"))
        self.assertEqual((read_speed.level_chip(speed), read_speed.level_note(speed)), (("7x16", "soft"), "3개 함께"))
        self.assertEqual(read_speed.line(speed), "파일 6,000만개 · 분당 100만개 · 7x16 (3개 함께) · 기대만큼 93%")
        self.assertEqual((read_speed.files_text(None), read_speed.rate_text(None), read_speed.line(None)), ("-", "-", ""))
        self.assertIsNone(read_speed.verdict_chip(None))

    def test_a_backup_says_what_it_read_and_how_fast_it_looked(self):
        """읽은 파일 · 전체 · 분당 폴더 - 읽지 않은 파일을 읽은 것처럼 말하지 않는다."""

        kept = _speed(189_000_000, 2220.0, None, folders=10_500_000, kept=187_360_000, note=read_speed.KEPT)
        self.assertEqual((read_speed.files_text(kept), read_speed.whole_text(kept)), ("164만", "전체 1.9억"))
        self.assertEqual(read_speed.rate_text(kept), "분당 폴더 28만개")
        self.assertEqual(read_speed.verdict_chip(kept), ("바뀐 폴더만", "soft"))
        self.assertEqual(read_speed.percent_chip(kept), ("바뀐 폴더만", "soft"), "좁은 표에서도 까닭을")
        self.assertEqual(read_speed.line(kept),
                         "파일 1.9억개 가운데 164만개 읽음 · 분당 폴더 28만개 · 7x16 (3개 함께) · 바뀐 폴더만")
        # 옛 기록 - 몇 개를 읽었는지 모른다
        old = _speed(189_000_000, 2220.0, None, folders=None, kept=None, note=read_speed.KEPT, rough=True)
        self.assertEqual((read_speed.files_text(old), read_speed.whole_text(old)), ("1.9억", "전체 · 읽은 수 모름"))
        self.assertEqual((read_speed.rate_text(old), read_speed.percent_chip(old)), ("-", ("바뀐 폴더만", "soft")))
        self.assertEqual(read_speed.line(old), "파일 1.9억개 · 7x16 (3개 함께) · 바뀐 폴더만")
        self.assertIn("몇 개를 읽었는지는 모릅니다", read_speed.tip(old))
        self.assertNotIn("분당", read_speed.tip(old))
        # 다 읽은 계정은 전체를 따로 말할 것이 없다
        self.assertEqual(read_speed.whole_text(_speed()), "")
        self.assertEqual((read_speed.whole_text(None), read_speed.files_line(None)), ("", ""))

    def test_every_verdict_says_what_it_is(self):
        for ratio, more, text in ((1.3, {}, "빠름 130%"), (0.55, {}, "느림 55%"), (0.34, {}, "많이 느림 34%"),
                                  (0.55, {"usual": 0.5}, "늘 이쯤 55%"), (None, {"note": read_speed.KEPT}, "바뀐 폴더만"),
                                  (None, {"note": read_speed.NO_TEST}, "견줄 시험 없음"),
                                  (None, {"note": read_speed.SHORT}, "짧아 견주지 않음"),
                                  (None, {"note": read_speed.NO_LEVEL}, "세기 기록 없음")):
            with self.subTest(text=text):
                self.assertEqual(read_speed.verdict_chip(_speed(ratio=ratio, **more))[0], text)

    def test_the_tip_answers_why(self):
        slow = read_speed.tip(_speed(12_000_000, ratio=0.4, folders=100, usual=0.9, held=600.0, measured=11_000_000))
        for word in ("분당 파일 20만개", "기대한 것은 분당 50만개", "부하 시험 12/18 · vwp01", "다른 실행에서는 기대의 90%",
                     "평균 12만개", "안전장치로 선 시간 10분", "다시 읽은 파일 100만개"):
            self.assertIn(word, slow)
        kept = read_speed.tip(_speed(ratio=None, kept=50_000_000, note=read_speed.KEPT))
        for word in ("폴더 600만개", "바뀌었는지 확인", "파일 1,000만개만 다시 읽음", "1시간", "전체 파일은 6,000만개"):
            self.assertIn(word, kept)
        self.assertNotIn("가운데", kept, "'4.1억개 가운데 4.1억개는 그대로' 는 말이 아니다 - 줄인 수로는 같아 보인다")
        few = read_speed.tip(_speed(kept=6_000_000))
        self.assertIn("파일 6,000만개 가운데 600만개는 폴더가 그대로라", few)
        self.assertIn("분당 파일 90만개", few)
        still = _speed(ratio=None, kept=60_000_000, note=read_speed.KEPT)
        self.assertIn("다시 읽은 파일 없음", read_speed.tip(still))
        self.assertEqual(read_speed.files_line(still), "파일 6,000만개 · 다시 읽은 것 없음", "'0개 읽음' 은 못 읽은 것 같다")
        self.assertNotIn("기대한 것은", kept)
        self.assertNotIn("분당 파일", kept, "읽은 파일로 나눈 빠르기도 이 계정의 빠르기가 아니다")
        self.assertIn("부하 시험", read_speed.tip(_speed(ratio=None, note=read_speed.NO_TEST)))
        self.assertIn("기록이 없습니다", read_speed.tip(None))

    def test_every_text_exists_in_both_languages(self):
        speeds = [_speed(ratio=ratio, note=note, usual=usual, so_far=True, rough=True, held=600.0, folders=100)
                  for ratio, note in ((1.3, ""), (0.9, ""), (0.5, ""), (0.2, ""), (None, read_speed.KEPT),
                                      (None, read_speed.NO_TEST), (None, read_speed.SHORT), (None, read_speed.NO_LEVEL))
                  for usual in (None, 0.2, 0.5)]
        speeds += [_speed(level="4x16"), _speed(level_share=0.6), _speed(together=1.0), _speed(folders=None),
                   _speed(ratio=None, note=read_speed.KEPT, kept=59_000_000), _speed(kept=6_000_000),
                   _speed(ratio=None, note=read_speed.KEPT, kept=None, folders=None)]
        for language in ("ko", "en"):
            i18n.set_language(language)
            for speed in speeds:
                told = "\n".join((read_speed.tip(speed), read_speed.level_tip(speed), read_speed.line(speed),
                                  read_speed.level_note(speed), read_speed.verdict_chip(speed)[0],
                                  read_speed.whole_text(speed), read_speed.rate_text(speed)))
                self.assertNotIn("rate.", told, (language, speed))
                self.assertNotIn("{", told, (language, speed))


class CodeTests(unittest.TestCase):
    """오류 보고 한 줄 끝의 `R7x16-85-34` - 판정의 금을 실기의 값으로 맞추려고 받는다."""

    def told(self, *speeds):
        blocks = [_block(f"a{index}", NIGHT, NIGHT + HOUR) for index, _speed in enumerate(speeds)]
        for block, speed in zip(blocks, speeds):
            block.speed = speed
        return read_speed.code_token(_story(*blocks))

    def test_the_middle_and_the_slowest(self):
        self.assertEqual(self.told(_speed(ratio=0.85), _speed(ratio=0.34), _speed(ratio=0.9), None,
                                   _speed(ratio=None, note=read_speed.KEPT)), "R7x16-85-34")
        self.assertEqual(self.told(_speed(ratio=0.86), _speed(seconds=9000.0, ratio=0.7, level="1x16")), "R1x16-78-70",
                         "더 오래 돈 세기")

    def test_nothing_to_compare_with(self):
        self.assertEqual(self.told(_speed(ratio=None, note=read_speed.NO_TEST)), "R7x16-x")
        self.assertEqual(self.told(_speed(ratio=None, note=read_speed.KEPT, kept=None)), "R7x16-x",
                         "몇 개를 읽었는지 몰라도 어느 세기였는지는 안다")
        self.assertEqual((self.told(), self.told(None), read_speed.code_token(None)), ("", "", ""))

    def test_the_decoder_reads_it(self):
        lines = feedback.decode("SM V1231.1 Z-w1-e0 Gn2-0-x R7x16-85-34", {})
        self.assertTrue(any("지난밤" in line and "세기 7x16" in line and "가운데 85%" in line and "가장 느린 계정 34%" in line
                            for line in lines), lines)
        self.assertFalse(any(": ?" in line for line in lines), lines)
        lines = feedback.decode("SM V1231.1 Z-w1-e0 R7x16-x", {})
        self.assertTrue(any("견줄 부하 시험이 없음" in line for line in lines), lines)
        self.assertFalse(any(": ?" in line for line in lines), lines)


# ---------------------------------------------------------------------------
# 세는 쪽 - 순회 -> 시계 -> 밤 기록 · 진행 판
# ---------------------------------------------------------------------------

class _Scan(unittest.TestCase):
    """진짜 순회로 재는 계정 하나 - 폴더 넷에 파일 열씩."""

    KIND = config_module.ACCOUNT_KIND_PROJECT

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.root = Path(tmp.name) / "acct"
        for folder in ("a", "a/x", "b", "b/y"):
            made = self.root / folder
            made.mkdir(parents=True)
            for index in range(10):
                (made / f"f{index}.dat").write_bytes(b"x")
        for folder, _dirs, _files in os.walk(self.root):
            os.utime(folder, (1_700_000_000, 1_700_000_000))
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_PYTHON
        self.config.settings.daytime_scan = False
        self.account = config_module.add_account(self.config, "acct", str(self.root), data_dir=self.data_dir,
                                                 kind=self.KIND)

    def night(self, day=29):
        nightly_scan.run_nightly_scan(
            self.data_dir, self.config, bypass_window=True, clock=lambda: datetime(2026, 12, day, 23, 0),
            top_level_lister=lambda path: [os.path.join(path, name) for name in sorted(os.listdir(path))],
            baseline_warmup_seconds=0.0)
        with scan_store.session(self.data_dir) as conn:
            run = scan_store.latest_run(conn)
            return dict(journal.rows(conn, run["run_id"])[0])


class CountedByTheWalkTests(_Scan):
    def test_the_measured_tree_keeps_what_the_walk_counted(self):
        """12-18 부터 12-30 까지 `measure_tree` 가 이 수를 옮기지 않아 밤 기록의 `items` 가 늘 0 이었다."""

        outcome = detail_scan.measure_tree(str(self.root / "a"), 60, engine=detail_scan.ENGINE_PYTHON, workers=2)
        self.assertEqual((outcome.file_count, outcome.dir_count, outcome.kept_files), (20, 2, 0))
        self.assertEqual(outcome.parked_seconds, 0.0)

    def test_the_night_writes_down_files_and_folders(self):
        row = self.night()
        self.assertEqual((row["items"], row["files"], row["measured_files"], row["kept_files"]), (44, 40, 40, 0))
        self.assertEqual(row["held_seconds"], 0.0, "안전장치가 없던 실행 - 선 적이 없다 (모르는 것이 아니다)")

    def test_du_does_not_know_the_files(self):
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_DU
        from tests.test_nightly_scan import FakeCommandRunner

        with patch("smvwp.detail_scan.subprocess.run", side_effect=FakeCommandRunner()):
            row = self.night()
        self.assertIsNone(row["files"], "0개가 아니라 모르는 것이다")

    def test_the_time_the_guard_parked_the_walk_is_not_walking_time(self):
        clock = {"now": 100.0}

        def measure(*_args, **_kwargs):
            clock["now"] += 90.0
            return detail_scan.DuTreeOutcome(entries=[("/p/a", 10)], root_size_kb=10, completed=True, file_count=7,
                                             dir_count=1, kept_files=0, parked_seconds=30.0)

        with scan_store.session(self.data_dir) as conn:
            scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, 1, ["/p/a"])
            checkpoint = scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1)
            detail_scan.begin_clock("a1")
            self.addCleanup(detail_scan.take_clock, "a1")
            fake = type("T", (), {"monotonic": staticmethod(lambda: clock["now"]), "sleep": staticmethod(time.sleep)})
            with patch.object(detail_scan, "time", fake), patch.object(detail_scan, "measure_tree", measure):
                detail_scan.process_one_checkpoint(conn, checkpoint, 900, generation=1,
                                                   engine=detail_scan.ENGINE_PYTHON)
        taken = detail_scan.take_clock("a1")
        self.assertEqual((taken.walk_seconds, taken.files, taken.items), (60.0, 7, 8))

    def test_a_walk_says_how_long_everything_stood(self):
        with patch.object(walker, "HOLD_CHECK_SECONDS", 0.02), patch.object(walker, "PARK_SECONDS", 0.005):
            started = time.monotonic()
            outcome = walker.walk_tree(str(self.root), workers=2, hold=lambda: (
                0 if time.monotonic() - started < 0.4 else loadwatch.ALL_THREADS))
            self.assertTrue(outcome.completed)
            self.assertGreater(outcome.parked_seconds, 0.2)
            # 선 채로 끝난 걷기 (시간창 끝) 도 거기까지는 선 것이다
            started = time.monotonic()
            given_up = walker.walk_tree(str(self.root), workers=2, hold=lambda: (
                0 if time.monotonic() - started < 0.4 else walker.HOLD_GIVE_UP))
            self.assertGreater(given_up.parked_seconds, 0.2)

    def test_the_account_writes_down_how_long_the_guard_held_it(self):
        """폴더 사이에서 차례를 기다린 것과 걷던 자리에서 선 것 모두 - 그 계정이 시작한 뒤의 것만."""

        gate = nightly_scan._Throttle(1).gate("acct", lambda: False, lambda: False, 0, 1)
        with patch.object(gate, "paused", side_effect=[600.0, 780.0]), \
                scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "r1", "cron")
            journal.plan(conn, "r1", [journal.PlanRow(self.account.account_id, "acct", 0, 0, 0, "v",
                                                      journal.SHARE_PROJECT, scan_order.REASON_AGE, False)])
            nightly_scan._process_account(
                conn, self.data_dir, self.account, self.config.settings, lambda: NIGHT,
                nightly_scan._gated(gate, lambda: False), lambda: False,
                lambda path: [os.path.join(path, name) for name in os.listdir(path)], None, "r1", 0)
            row = journal.rows(conn, "r1")[0]
        self.assertEqual((row["status"], row["held_seconds"]), (journal.DONE, 180.0))

    def test_a_gate_counts_the_pause_that_is_still_going_on(self):
        throttle = nightly_scan._Throttle(2)
        gate = throttle.gate("a", lambda: False, lambda: False, 0, 1)
        self.assertEqual(gate.paused(), 0.0)
        throttle.set_allowed(0)
        self.assertEqual(gate.permit(), 0)
        with patch.object(loadwatch.time, "monotonic", return_value=time.monotonic() + 50):
            self.assertGreaterEqual(gate.paused(), 49.0)


class CountedFromMemoryTests(_Scan):
    KIND = config_module.ACCOUNT_KIND_BACKUP

    def test_a_backup_says_how_many_files_it_did_not_read_again(self):
        config_module.set_backup_roots(self.config, self.account.account_id, [str(self.root / "a")])
        first, second = self.night(28), self.night(29)
        self.assertEqual((first["files"], first["kept_files"]), (20, 0))
        self.assertEqual((second["files"], second["kept_files"]), (20, 20))
        self.assertEqual(self.units(), [(20, 20)], "재는 단위마다도 남긴다 - 시간대별 표가 쓴다")

    def units(self):
        """마지막 바퀴의 재는 단위마다 `(파일, 그 가운데 기억에서 꺼낸 것)`."""

        with scan_store.session(self.data_dir) as conn:
            last = scan_store.account_states(conn)[self.account.account_id].last_completed_generation
            return [(row["file_count"], row["kept_files"]) for row in
                    scan_store.results.unit_rows(conn, self.account.account_id, last, "file_count, kept_files")]

    def test_a_folder_that_changed_is_read_and_the_others_are_not(self):
        config_module.set_backup_roots(self.config, self.account.account_id, [str(self.root / "a"), str(self.root / "b")])
        self.night(28)
        (self.root / "a" / "x" / "new.dat").write_bytes(b"x")
        os.utime(self.root / "a" / "x", (1_700_000_500, 1_700_000_500))
        row = self.night(29)
        self.assertEqual((row["files"], row["kept_files"]), (41, 30), "바뀐 폴더 하나의 열하나만 읽었다")
        self.assertEqual(sorted(self.units()), [(20, 20), (21, 10)])
        block = night_story.load(self.data_dir, []).blocks[0]
        self.assertEqual((block.speed.read, block.tonight_files), (11, 41))
        self.assertEqual([(count, whole) for _hour, count, whole, _kb in block.hour_reads()], [(11, 41)])


class NothingKeptTests(_Scan):
    def test_a_project_has_no_memory_so_the_column_stays_empty(self):
        """프로젝트는 폴더 기억을 쓰지 않는다 - 수백만 줄에 0 을 적지 않고, 읽은 수는 파일 수 그대로다."""

        self.night()
        with scan_store.session(self.data_dir) as conn:
            kept = [row["kept_files"] for row in conn.execute("SELECT kept_files FROM baseline_results")]
        self.assertEqual(set(kept), {None})
        block = night_story.load(self.data_dir, []).blocks[0]
        self.assertEqual(block.hour_kept, [])
        self.assertEqual([(count, whole) for _hour, count, whole, _kb in block.hour_reads()], [(40, 40)])


class ReadingBoardTests(_Scan):
    """도는 중인 계정 - 스캔 프로세스가 '여기까지 읽은 것' 을 진행 판(`scan_now`)에 싣는다."""

    def test_the_folder_being_walked_counts_too(self):
        reached, go_on = threading.Event(), threading.Event()
        real = os.scandir

        def scandir(path):
            if os.path.basename(str(path)) == "x":
                reached.set()
                go_on.wait(20)
            return real(path)

        detail_scan.begin_clock("a1", paused=itertools.count(5.0, 2.0).__next__)
        self.addCleanup(detail_scan.take_clock, "a1")

        def scan():
            with scan_store.session(self.data_dir) as conn:
                scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, 1, [str(self.root / "a")])
                detail_scan.process_one_checkpoint(
                    conn, scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1), 900, generation=1,
                    engine=detail_scan.ENGINE_PYTHON, workers=1)

        with patch.object(walker.os, "scandir", scandir):
            lane = threading.Thread(target=scan)
            lane.start()
            self.assertTrue(reached.wait(20))
            told = detail_scan.reading()["a1"]
            go_on.set()
            lane.join(20)
        self.assertEqual((told["files"], told["items"], told["kept"], told["held"]), (10, 11, 0, 2.0))
        self.assertEqual(told["measured"], 10)
        self.assertGreaterEqual(told["walk"], 0.0)
        after = detail_scan.reading()["a1"]
        self.assertEqual((after["files"], after["items"]), (20, 22), "끝낸 폴더를 두 번 세지 않는다")
        detail_scan.take_clock("a1")
        self.assertEqual(detail_scan.reading(), {})

    def test_the_window_reads_it_from_every_lane(self):
        from smvwp import scan_now

        board = scan_now.Board()
        self.addCleanup(board.end)
        board.begin(self.data_dir, "run-1", role=scan_now.ROLE_GROUP, reading=lambda: {
            "a1": {"files": 10, "items": 11, "kept": 0, "walk": 4.0, "held": 0.0}}, group="acct")
        other = scan_now.now_dir(self.data_dir) / "vwp01-77.json"
        other.write_text(json.dumps({
            "run_id": "run-1", "role": "group", "pid": 77, "written_at": datetime.now(timezone.utc).isoformat(),
            "reading": {"a2": {"files": 3, "items": 4, "kept": 0, "walk": 1.0, "held": 0.0}}}), encoding="utf-8")
        now = scan_now.read(self.data_dir)
        self.assertEqual({name: item["files"] for name, item in now.reading.items()}, {"a1": 10, "a2": 3})

    def test_a_count_that_fails_does_not_stop_the_board(self):
        from smvwp import scan_now

        board = scan_now.Board()
        self.addCleanup(board.end)
        board.begin(self.data_dir, "run-1", reading=lambda: 1 / 0)
        self.assertEqual(scan_now.read(self.data_dir).reading, {})


# ---------------------------------------------------------------------------
# 이야기 - 밤 기록 · 결과 줄 · 진행 판에서
# ---------------------------------------------------------------------------

class _Nights(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        night_story._TOLD.clear()
        night_story._HOURS_CACHE.clear()
        loadtest.save(self.data_dir, REAL)

    def run_of(self, run_id, start, end, rows, threads=16, lanes=7, share=journal.SHARE_PROJECT):
        """`rows` 는 `(계정, 상태, 시작, 끝, {열: 값})`."""

        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, run_id, "cron")
            conn.execute("UPDATE scan_runs SET started_at = ?, ended_at = ?, status = ?, mode = 'night', "
                         "parallel_accounts = ?, walk_threads = ? WHERE run_id = ?",
                         (_iso(start), _iso(end) if end else None, "completed" if end else "running", lanes, threads,
                          run_id))
            journal.plan(conn, run_id, [
                journal.PlanRow(name, name, position, 0, 0, "v", share, scan_order.REASON_AGE, False)
                for position, (name, *_rest) in enumerate(rows)])
            for name, status, begun, ended, values in rows:
                columns = {"status": status, "started_at": _iso(begun), "ended_at": _iso(ended) if ended else None,
                           **values}
                conn.execute(f"UPDATE scan_run_accounts SET {', '.join(f'{key} = ?' for key in columns)} "
                             "WHERE run_id = ? AND account_id = ?", (*columns.values(), run_id, name))
            conn.commit()

    def results(self, account, generation, rows, completed=True):
        """`rows` 는 `(폴더, 때, 파일, KB, 깊이[, 그 가운데 기억에서 꺼낸 파일])`."""

        with scan_store.session(self.data_dir) as conn:
            for path, when, files, kb, depth, *kept in rows:
                conn.execute("INSERT INTO baseline_results (account_id, generation, path, size_kb, completed_at, "
                             "depth, file_count, kept_files) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (account, generation, path, kb, _iso(when), depth, files, *(kept or [None])))
                if depth == 0:
                    conn.execute("INSERT INTO scan_checkpoints (account_id, kind, generation, path, depth, status, "
                                 "size_kb, scanned_at) VALUES (?, 'baseline', ?, ?, 0, 'done', ?, ?)",
                                 (account, generation, path, kb, _iso(when)))
            if completed:
                conn.execute("INSERT OR REPLACE INTO account_scan_state (account_id, last_completed_generation) "
                             "VALUES (?, ?)", (account, generation))
            conn.commit()

    NEW = {"items": 66_000_000, "files": 60_000_000, "measured_files": 59_000_000, "kept_files": 0,
           "walk_seconds": 3300.0, "save_seconds": 60.0, "wait_seconds": 0.0, "held_seconds": 0.0}


class StoryTests(_Nights):
    def test_a_new_night_brings_its_own_numbers(self):
        self.run_of("r1", NIGHT, NIGHT + 8 * HOUR, [("a", journal.DONE, NIGHT, NIGHT + HOUR, self.NEW)])
        for story in (night_story.load(self.data_dir, []), night_story.history(self.data_dir, days=9999)[0]):
            speed = story.blocks[0].speed
            self.assertEqual((speed.files, speed.measured, speed.rough, speed.verdict),
                             (60_000_000, 59_000_000, False, read_speed.GOOD))
            self.assertEqual(speed.count, 59_000_000, "화면의 파일 수는 잰 파일 - 읽다 만 폴더를 다시 읽은 몫은 빼고")
            self.assertEqual((speed.level, speed.strengths), ("7x16", {"1x16": 3600.0}))

    def test_last_night_can_be_told_right_after_the_update(self):
        """판을 올린 날 - 지난밤 줄에는 파일 수가 없다. 그 밤이 남긴 결과 줄에서 센다."""

        old = {"items": 0, "walk_seconds": 3480.0, "save_seconds": 60.0, "wait_seconds": 0.0}
        self.run_of("r1", NIGHT, NIGHT + 8 * HOUR, [("a", journal.DONE, NIGHT, NIGHT + HOUR, old)])
        self.results("a", 3, [("/p/a", NIGHT + 20 * MINUTE, 30_000_000, 1024 ** 3, 0),
                              ("/p/a/deep", NIGHT + 20 * MINUTE, 9_000_000, 1024 ** 2, 1),
                              ("/p/b", NIGHT + 59 * MINUTE, 25_000_000, 1024 ** 3, 0)])
        self.results("a", 2, [("/p/a", NIGHT - 24 * HOUR, 7, 1, 0)])       # 앞 바퀴의 것은 그 밤이 아니다
        for story in (night_story.load(self.data_dir, []), night_story.history(self.data_dir, days=9999)[0]):
            speed = story.blocks[0].speed
            self.assertEqual((speed.count, speed.rough), (55_000_000, True))
            self.assertEqual(speed.verdict, read_speed.GOOD)

    def test_a_running_account_is_told_by_the_scan_itself(self):
        from smvwp import scan_now

        start = datetime.now().replace(microsecond=0) - HOUR
        self.run_of("r1", start, None, [("a", journal.RUNNING, start, None, {})])
        board = scan_now.Board()
        self.addCleanup(board.end)
        board.begin(self.data_dir, "r1", role=scan_now.ROLE_GROUP, group="a", reading=lambda: {
            "a": {"files": 60_000_000, "items": 66_000_000, "kept": 0, "walk": 3300.0, "held": 120.0}})
        for story in (night_story.load(self.data_dir, [], live_run_id="r1"), night_story.live(self.data_dir, "r1")):
            speed = story.blocks[0].speed
            self.assertEqual((speed.count, speed.so_far, speed.rough), (60_000_000, True, False))
            self.assertEqual((speed.seconds, speed.held, speed.verdict), (3300.0, 120.0, read_speed.GOOD))

    def test_a_running_account_of_an_older_scan_is_told_by_its_finished_folders(self):
        start = datetime.now().replace(microsecond=0) - 2 * HOUR
        self.run_of("r1", start, None, [("a", journal.RUNNING, start, None, {})])
        self.results("a", 1, [("/p/a", start + HOUR, 77_000_000, 1024, 0)], completed=False)
        for story in (night_story.load(self.data_dir, [], live_run_id="r1"), night_story.live(self.data_dir, "r1")):
            speed = story.blocks[0].speed
            self.assertEqual((speed.count, speed.seconds, speed.so_far), (77_000_000, 3600.0, True))
            self.assertEqual(speed.verdict, read_speed.GOOD)

    def test_the_guard_that_slowed_the_running_scan_is_seen_by_the_live_card(self):
        """낮 1x16 을 1x1 로 낮춘 실행 - 그 세기의 빠르기를 '많이 느림' 이라 하면 안 된다."""

        start = datetime.now().replace(microsecond=0) - 2 * HOUR
        self.run_of("r1", start, None, [("a", journal.RUNNING, start, None, {})], lanes=1)
        self.results("a", 1, [("/p/a", start + HOUR, 5_400_000, 1024, 0)], completed=False)
        guard = loadguard.Journal(self.data_dir, "r1", host="vwp01")
        with patch.object(loadguard, "_utc_iso", return_value=_iso(start + timedelta(seconds=1))):
            guard.write({"kind": loadguard.KIND_DOWN, "from": "1x16", "to": "1x1", "top": "1x16", "mode": "day"})
        speed = night_story.live(self.data_dir, "r1").blocks[0].speed
        self.assertEqual((speed.level, speed.lowered, speed.verdict), ("1x1", True, read_speed.GOOD))

    def test_what_this_account_usually_does(self):
        half = dict(self.NEW, items=33_000_000, files=30_000_000)
        for day in range(3):
            start = NIGHT - day * 24 * HOUR
            self.run_of(f"r{day}", start, start + 8 * HOUR, [("a", journal.DONE, start, start + HOUR, half)])
        history = night_story.history(self.data_dir, days=9999)
        self.assertEqual({story.blocks[0].speed.verdict for story in history}, {read_speed.USUAL})
        night = night_story.load(self.data_dir, [])
        self.assertEqual(night.blocks[0].speed.verdict, read_speed.SLOW, "혼자서는 모른다")
        night_story.share_passes(night, history)
        self.assertEqual(night.blocks[0].speed.verdict, read_speed.USUAL)

    def test_files_hour_by_hour_come_from_the_results(self):
        """15분에 끊긴 큰 폴더의 끝낸 조각은 체크포인트 줄에 없다 - 결과 줄에는 있다."""

        self.run_of("r1", NIGHT, NIGHT + 8 * HOUR, [("a", journal.DONE, NIGHT, NIGHT + 2 * HOUR, self.NEW)])
        self.results("a", 1, [("/p/a", NIGHT + 20 * MINUTE, 100, 1000, 0), ("/p/b", NIGHT + 70 * MINUTE, 40, 500, 0)])
        with scan_store.session(self.data_dir) as conn:
            conn.execute("DELETE FROM scan_checkpoints WHERE path = '/p/a'")
            conn.commit()
        block = night_story.load(self.data_dir, []).blocks[0]
        self.assertEqual(block.hour_files, [(NIGHT, 100, 1000), (NIGHT + HOUR, 40, 500)])

    def test_a_backup_hour_by_hour_says_what_was_read(self):
        """바뀐 폴더에서 읽은 것 - 새벽 두 시 칸이 '4.1억' 이라 하면 두 시간 만에 4억 개를 읽은 것으로 보인다."""

        done = {**self.NEW, "items": 70_000_000, "files": 60_000_000, "measured_files": 60_000_000,
                "kept_files": 59_000_000}
        self.run_of("r1", NIGHT, NIGHT + 8 * HOUR, [("b", journal.DONE, NIGHT, NIGHT + 3 * HOUR, done)],
                    share=journal.SHARE_BACKUP)
        self.results("b", 1, [("/b/1", NIGHT + 20 * MINUTE, 40_000_000, 1000, 0, 39_000_000),
                              ("/b/2", NIGHT + 30 * MINUTE, 5_000_000, 100, 0, 5_000_000),
                              ("/b/3", NIGHT + 70 * MINUTE, 15_000_000, 500, 0, 15_000_000),
                              ("/b/4", NIGHT + 130 * MINUTE, 9, 5, 0, None)])
        night_view.write(self.data_dir)
        for story in (night_story.load(self.data_dir, []), night_view.read(self.data_dir)[0]):
            block = story.blocks[0]
            self.assertEqual(block.hour_files, [(NIGHT, 45_000_000, 1100), (NIGHT + HOUR, 15_000_000, 500),
                                                (NIGHT + 2 * HOUR, 9, 5)], "센 파일은 그대로 (옛 창도 읽는다)")
            self.assertEqual(block.hour_kept, [(NIGHT, 44_000_000), (NIGHT + HOUR, 15_000_000), (NIGHT + 2 * HOUR, None)])
            self.assertEqual(block.hour_reads(), [(NIGHT, 1_000_000, 45_000_000, 1100), (NIGHT + HOUR, 0, 15_000_000, 500),
                                                  (NIGHT + 2 * HOUR, None, 9, 5)], "모르는 시간은 모른다고")
            self.assertEqual(block.speed.read, 1_000_000)

    def test_hours_of_a_backup_measured_by_an_older_version(self):
        """판 .31.1 까지의 결과 줄에는 꺼낸 수가 없다 - 센 파일을 읽은 것이라 하지 않는다."""

        self.run_of("r1", NIGHT, NIGHT + 8 * HOUR, [("b", journal.DONE, NIGHT, NIGHT + HOUR, self.NEW)],
                    share=journal.SHARE_BACKUP)
        self.results("b", 1, [("/b/1", NIGHT + 20 * MINUTE, 40_000_000, 1000, 0)])
        block = night_story.load(self.data_dir, []).blocks[0]
        self.assertEqual(block.hour_reads(), [(NIGHT, None, 40_000_000, 1000)])
        # 옛 판의 수집이 쓴 파일에는 칸조차 없다
        block.hour_kept = []
        self.assertEqual(block.hour_reads(), [(NIGHT, None, 40_000_000, 1000)])

    def test_a_run_that_was_killed_is_counted_only_until_it_died(self):
        """끝을 못 적은 줄 - 다음 실행이 이어서 잰 것까지 그 실행이 읽은 것으로 세면 안 된다."""

        self.run_of("r1", NIGHT, NIGHT + 2 * HOUR, [("a", journal.RUNNING, NIGHT, None, {})])
        self.results("a", 1, [("/p/a", NIGHT + HOUR, 77_000_000, 1000, 0), ("/p/b", NIGHT + 9 * HOUR, 5_000, 500, 0)])
        for story in (night_story.load(self.data_dir, [], live_run_id=""),
                      night_story.history(self.data_dir, days=9999, live_run_id="")[0]):
            block = story.blocks[0]
            self.assertEqual(block.outcome, night_story.OUT_CUT)
            self.assertEqual((block.speed.count, block.speed.seconds), (77_000_000, 3600.0))
        self.assertEqual(night_story.load(self.data_dir, [], live_run_id="").blocks[0].hour_files,
                         [(NIGHT + HOUR, 77_000_000, 1000)])

    def test_the_error_report_names_every_account(self):
        """`자세히 복사` - 계정마다 한 줄, 느린 계정은 짐작되는 까닭까지."""

        slow = dict(self.NEW, items=20_000_100, files=20_000_000)
        self.run_of("r1", NIGHT, NIGHT + 8 * HOUR, [("a", journal.DONE, NIGHT, NIGHT + HOUR, self.NEW),
                                                    ("b", journal.DONE, NIGHT + 2 * HOUR, NIGHT + 3 * HOUR, slow),
                                                    ("c", journal.PLANNED, NIGHT, None, {"started_at": None})])
        with patch.object(night_story, "HISTORY_DAYS", 9999.0):
            token, lines = error_report.speed_lines(self.data_dir)
        self.assertEqual(token, "R7x16-55-25")
        [first] = [line for line in lines if line.startswith("a ")]
        self.assertIn("22:00 → 23:00 · 파일 5,900만개 · 분당 109만개 · 7x16 (혼자) · 기대만큼 84%", first)
        self.assertTrue(any(line.startswith("b ") and "많이 느림 25%" in line for line in lines), lines)
        self.assertTrue(any("폴더 하나에 파일이 평균" in line for line in lines), "느린 계정은 까닭도")
        self.assertFalse(any(line.startswith("c ") for line in lines))
        # 스캔 DB 를 못 여는 창도 같은 것을 (수집이 써 둔 파일에서)
        night_view.write(self.data_dir)
        with patch.object(night_view, "tell", side_effect=OSError("DB 를 못 연다")):
            self.assertEqual(error_report.speed_lines(self.data_dir)[0], token)
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(error_report.speed_lines(Path(empty)), ("", []))

    def test_the_window_that_cannot_open_the_database_sees_the_same(self):
        self.run_of("r1", NIGHT, NIGHT + 8 * HOUR, [("a", journal.DONE, NIGHT, NIGHT + HOUR, self.NEW)])
        self.results("a", 1, [("/p/a", NIGHT + 20 * MINUTE, 100, 1000, 0)])
        night_view.write(self.data_dir)
        night, _history, _live = night_view.read(self.data_dir)
        told = night_story.load(self.data_dir, live_run_id="")
        self.assertEqual(night.blocks[0].speed, told.blocks[0].speed)
        self.assertEqual(night.blocks[0].hour_files, told.blocks[0].hour_files)

    def test_a_new_load_test_changes_what_is_expected(self):
        """끝난 실행의 이야기는 다시 읽지 않지만, 견줄 시험이 바뀌면 다시 셈한다."""

        self.run_of("r1", NIGHT, NIGHT + 8 * HOUR, [("a", journal.DONE, NIGHT, NIGHT + HOUR, self.NEW)])
        self.assertEqual(night_story.history(self.data_dir, days=9999)[0].blocks[0].speed.expected, 23_800.0)
        time.sleep(0.02)
        loadtest.save(self.data_dir, _test(_step(1, 16, 50_000.0), at="2026-12-30T13:00:00+00:00"))
        self.assertEqual(night_story.history(self.data_dir, days=9999)[0].blocks[0].speed.expected, 50_000.0)
        self.assertEqual(night_story.load(self.data_dir, []).blocks[0].speed.expected, 50_000.0)


if __name__ == "__main__":
    unittest.main()
