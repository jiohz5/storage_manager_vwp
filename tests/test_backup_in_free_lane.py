"""밤 - 프로젝트가 비운 갈래를 백업이 바로 받는다 (2026-12-30).

사용자 "모든 프로젝트 계정이 끝날 때까지 백업 계정을 쉬고 있는 게 아니라, 프로젝트 계정 한 라인 끝나면 바로 시작하면
되지 왜 다 끝날 때까지 기다리는가". 판 .29.5 까지는 가장 큰 프로젝트 하나가 01:24 까지 돌면 나머지 여섯 갈래가 그때까지
놀았다. 프로젝트가 먼저인 것은 그대로다 - 걸 수 있는 프로젝트가 하나라도 있으면 그것부터, 다시 재기로 한 프로젝트도
백업보다 먼저."""

import concurrent.futures
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import daily_pass, lane_queue, night_plan, night_story, nightly_scan, scan_store
from smvwp.locales import en, ko
from smvwp.scan_store import run_accounts as journal
from tests.test_daily_pass import HOUR, build
from tests.test_lanes import RunLanesTests, accounts, volumes
from tests.test_shift_order import _KindHarness

TEXTS = {"ko": ko.STRINGS, "en": en.STRINGS}


class QueueTests(unittest.TestCase):
    def queue(self, spec, after, per_volume=1, **kwargs):
        self.items = {item.name: item for item in accounts(spec)}
        items = list(self.items.values())
        return lane_queue.LaneQueue(items, volumes(items), per_volume, after=set(after.split()), **kwargs)

    def take(self, queue, **kwargs):
        item = queue.take(**kwargs)
        return item.name if item is not None else None

    def test_a_backup_is_taken_only_when_no_project_can_run(self):
        queue = self.queue("p1:v1 p2:v1 p3:v2 bk:v3", "bk")
        self.assertEqual([self.take(queue) for _ in range(4)], ["p1", "p3", "bk", None], "p2 는 볼륨이 차서 못 건다")
        queue.done(self.items["p1"])
        self.assertEqual(self.take(queue), "p2")

    def test_even_a_backup_left_half_done_waits_for_a_project_that_can_run(self):
        queue = self.queue("p:v1 bk:v2", "bk", urgent={"bk"})
        self.assertEqual([self.take(queue), self.take(queue)], ["p", "bk"])

    def test_a_project_put_back_last_still_goes_before_the_backups(self):
        queue = self.queue("p1:v1 p2:v2 bk1:v3 bk2:v4", "bk1 bk2")
        first = self.items[self.take(queue)]
        queue.done(first)
        queue.put_back(first, last=True)
        self.assertEqual([self.take(queue) for _ in range(4)], ["p2", "p1", "bk1", "bk2"])
        turns = [queue.turn(self.items[name]) for name in ("p2", "p1", "bk1", "bk2")]
        self.assertEqual(turns, sorted(turns), "안전장치가 갈래를 줄여도 프로젝트가 이어 돈다")

    def test_a_lane_can_be_kept_for_the_projects(self):
        queue = self.queue("bk:v3", "bk")
        self.assertIsNone(self.take(queue, first_only=True))
        self.assertEqual(self.take(queue), "bk")


class LaneTests(RunLanesTests):
    """`_run_lanes` 를 스레드로 흉내 낸 갈래로."""

    def run_night(self, spec, after, lanes=2, jobs=None, **kwargs):
        items, outcomes = accounts(spec), []

        def work(_lane, _turn, item):
            with self.lock:
                self.started.append(item.name)
            try:
                return (jobs or {}).get(item.name, self.outcome)(item)
            finally:
                with self.lock:
                    self.finished.append(item.name)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            status = nightly_scan._run_lanes(
                self.data_dir, items, lanes, 1, lambda lane, turn, item: pool.submit(work, lane, turn, item),
                lambda: False, lambda: False, outcomes, after=set(after.split()), **kwargs)
        return status, {outcome.account_name: outcome.baseline_status for outcome in outcomes}

    def test_the_backup_takes_the_lane_the_first_project_left(self):
        begun = threading.Event()

        def big(item):
            self.assertTrue(begun.wait(5), "백업이 큰 프로젝트가 끝나기를 기다린다")
            return self.outcome(item)

        def backup(item):
            begun.set()
            return self.outcome(item)

        status, ends = self.run_night("big:v1 small:v2 bk:v3", "bk", jobs={"big": big, "bk": backup})
        self.assertEqual((status, set(ends.values())), (nightly_scan.STATUS_COMPLETED, {"done"}))
        self.assertEqual(self.started, ["big", "small", "bk"])

    def test_a_project_waiting_to_be_measured_again_keeps_one_lane(self):
        """스캔 DB 가 잠겨 1분 뒤 다시 재기로 한 프로젝트 - 그새 백업 둘이 갈래를 다 받으면 그 밤에는 못 잰다."""

        answers = [True]
        release = threading.Event()

        def locked(item):
            busy = bool(answers and answers.pop())
            if not busy:
                release.set()
            return self.outcome(item, "error" if busy else "done", busy=busy)

        def backup(item):
            release.wait(5)
            return self.outcome(item)

        with patch.object(nightly_scan, "LOCK_ROUND_WAITS", (0.3, 0.3)):
            _status, ends = self.run_night("p:v1 q:v2 bk1:v3 bk2:v4", "bk1 bk2",
                                           jobs={"p": locked, "bk1": backup, "bk2": backup})
        self.assertEqual(set(ends.values()), {"done"})
        self.assertLess(len(self.started) - self.started[::-1].index("p") - 1, self.started.index("bk2"),
                        f"p 를 다시 잰 것이 둘째 백업보다 먼저: {self.started}")

    def test_a_project_that_gave_up_is_tried_once_more_when_the_projects_are_done(self):
        """예전에는 뒤 몫의 맨 앞에서 다시 쟀다 (`unfinished`) - 한 줄이 되어도 그 기회는 그대로."""

        answers = ["error", "error", "done"]

        def shaky(item):
            return self.outcome(item, answers.pop(0))

        _status, ends = self.run_night("p:v1 q:v2 bk:v3", "bk", jobs={"p": shaky})
        self.assertEqual(ends, {"p": "done", "q": "done", "bk": "done"})
        self.assertEqual(self.started.count("p"), 3)

    def test_it_gives_up_after_that(self):
        _status, ends = self.run_night("p:v1 q:v2 bk:v3", "bk", jobs={"p": lambda item: self.outcome(item, "error")})
        self.assertEqual(ends["p"], "error")
        self.assertEqual(self.started.count("p"), 4)


# 물려받은 시험을 여기서 또 돌리지 않는다.
for _name in [name for name in dir(RunLanesTests) if name.startswith("test_")]:
    setattr(LaneTests, _name, None)


class NightRunTests(_KindHarness, unittest.TestCase):
    """실행 하나를 통째로 - 계정 a · b 는 프로젝트, c 는 백업."""

    def big_waits_for_the_backup(self):
        """a 는 c 가 시작할 때까지 끝나지 않는다."""

        begun, real, late = threading.Event(), nightly_scan._process_account, []

        def slow(conn, data_dir, account, *args, **kwargs):
            if account.name == "c":
                begun.set()
            elif account.name == "a" and not begun.wait(5):
                late.append("a")
            return real(conn, data_dir, account, *args, **kwargs)

        patcher = patch.object(nightly_scan, "_process_account", side_effect=slow)
        patcher.start()
        self.addCleanup(patcher.stop)
        return late

    def test_the_backup_starts_while_the_big_project_still_runs(self):
        for number, daytime in enumerate((False, True)):
            with self.subTest(daytime=daytime):
                self.config.settings.daytime_scan = daytime
                late = self.big_waits_for_the_backup()
                summary = self._run(now=self.WEEKDAY_NIGHT + timedelta(days=number), parallel_accounts=2)
                self.assertEqual(late, [], "백업이 a 가 끝나기를 기다린다")
                self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
                self.assertEqual(sorted(o.account_name for o in summary.accounts), ["a", "b", "c"])
                self.assertEqual(summary.parallel_accounts, 2)

    def test_the_night_record_still_says_who_was_first_in_line(self):
        self._run(now=self.WEEKDAY_NIGHT, parallel_accounts=2)
        with scan_store.session(self.data_dir) as conn:
            run = scan_store.last_runs(conn, 1)[0]
            rows = {row["account_name"]: (row["phase"], row["share"]) for row in journal.rows(conn, run["run_id"])}
        self.assertEqual(rows, {"a": (0, journal.SHARE_PROJECT), "b": (0, journal.SHARE_PROJECT),
                                "c": (1, journal.SHARE_BACKUP)})

    def test_with_one_lane_the_backup_comes_last(self):
        self._run(now=self.WEEKDAY_NIGHT, parallel_accounts=1)
        self.assertEqual(self.starts(), ["a", "b", "c"])

    def test_by_day_the_projects_still_wait_for_every_backup(self):
        """낮은 그대로 - 사람이 일하는 볼륨이라 빈 갈래가 있다고 프로젝트를 더 걸지 않는다."""

        for account in self.accounts[1:]:
            account.kind = config_module.ACCOUNT_KIND_BACKUP
        self.config.settings.daytime_parallel_volumes = 3
        self._run(now=datetime(2026, 11, 30, 12, 0))
        first = self.events.index(("start", "a"))
        for name in ("b", "c"):
            self.assertLess(self.events.index(("end", name)), first, self.events)


class PreviewTests(unittest.TestCase):
    def fill(self, spec, then, hours=8, lanes=2, per_volume=1):
        def works(text, backup=False):
            return [night_plan.Work(name, name, float(need) * HOUR, backup)
                    for name, _volume, need in (item.split(":") for item in text.split())]

        places = {item.split(":")[0]: item.split(":")[1] for item in f"{spec} {then}".split()}
        opens = datetime(2026, 12, 28, 22, 0)
        return night_plan.fill(opens, opens + timedelta(hours=hours) if hours else None, works(spec), places,
                               lanes, per_volume, works(then, True))

    def test_the_forecast_puts_the_backup_in_the_free_lane(self):
        plan = self.fill("p:v1:3 q:v2:1", "bk:v3:5")
        self.assertEqual((plan.turn_of("bk").start.hour, plan.turn_of("bk").lane), (23, 1), "q 의 갈래가 빈 23시에")

    def test_projects_waiting_for_a_lane_go_before_the_backup(self):
        plan = self.fill("p:v1:3 q:v2:1 r:v3:1", "bk:v4:5")
        self.assertEqual([(turn.name, turn.start.hour) for turn in plan.turns],
                         [("p", 22), ("q", 22), ("r", 23), ("bk", 0)])

    def test_a_backup_that_got_no_lane_is_named(self):
        plan = self.fill("p:v1:9 q:v2:9", "bk:v4:5")
        self.assertEqual([work.name for work in plan.waiting], ["bk"])

    def test_the_forecast_and_the_real_lanes_agree(self):
        spec, then = "a:v1:3 b:v1:1 c:v2:2 d:v3:1", "x:v2:4 y:v4:1"
        plan = self.fill(spec, then, hours=None)
        need = {item.split(":")[0]: float(item.split(":")[2]) for item in f"{spec} {then}".split()}
        items = accounts(" ".join(":".join(item.split(":")[:2]) for item in f"{spec} {then}".split()))
        clock, finish, order = {"now": 0.0}, {}, []

        def launch(lane, _turn, item):
            order.append((item.name, lane))
            future = concurrent.futures.Future()
            finish[future], future.item = clock["now"] + need[item.name], item
            return future

        def wait(pending, timeout=None, return_when=None):
            soonest = min(pending, key=lambda future: finish[future])
            clock["now"] = finish[soonest]
            soonest.set_result(nightly_scan.AccountOutcome(soonest.item.account_id, soonest.item.name, "done", 1))
            return {soonest}, set()

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(nightly_scan, "volumes_of", return_value=volumes(items)), \
                patch.object(nightly_scan.concurrent.futures, "wait", side_effect=wait):
            nightly_scan._run_lanes(Path(tmp), items, 2, 1, launch, lambda: False, lambda: False, [], after={"x", "y"})
        self.assertEqual(order, [(turn.name, turn.lane) for turn in plan.turns])


class DailyPassTests(unittest.TestCase):
    """하루 한 바퀴 되나 - 백업이 받는 밤은 '프로젝트가 다 끝난 뒤' 가 아니라 '빈 갈래가 난 뒤' 부터."""

    def test_the_backup_gets_the_night_from_the_first_free_lane(self):
        result = build([("a", "v1", 5), ("b", "v2", 1), ("x_backup", "v3", 6, True)], nightly_parallel_accounts=2)
        self.assertAlmostEqual(result.project_seconds, 5 * HOUR)
        self.assertAlmostEqual(result.left_night_seconds, 7 * HOUR)      # 한 시간 뒤부터 여덟 시간째까지
        self.assertAlmostEqual(result.night_seconds, 7 * HOUR)           # 1 + 6
        self.assertAlmostEqual(result.backup_share, 7 / 6)
        self.assertEqual(result.verdict, daily_pass.VERDICT_NIGHT)

    def test_with_one_lane_it_is_what_the_projects_leave(self):
        result = build([("a", "v1", 5), ("x_backup", "v2", 4, True)], nightly_parallel_accounts=1)
        self.assertAlmostEqual(result.night_seconds, 9 * HOUR)
        self.assertAlmostEqual(result.backup_share, 3 / 4)


class WhyTests(unittest.TestCase):
    """백업이 차례를 못 받은 밤 - 갈래를 끝까지 쥔 프로젝트와 다른 백업의 이름이 까닭이다."""

    def block(self, name, phase, outcome, start=None, end=None):
        at = lambda hour: None if hour is None else datetime(2026, 12, 29) + timedelta(hours=hour)  # noqa: E731
        return night_story.Block(
            account_id=name, name=name, share=journal.SHARE_BACKUP if phase else journal.SHARE_PROJECT, reason="age",
            deferred=bool(phase), phase=phase, lane=journal.LANE_OPEN if start is None else 0, volume="v", status="",
            started=at(start), ended=at(end), outcome=outcome, position=phase)

    def test_the_projects_that_held_a_lane_all_night_are_named_too(self):
        story = night_story.Story(
            run_id="r", mode=night_story.MODE_NIGHT, status="paused", started=datetime(2026, 12, 28, 22),
            ended=datetime(2026, 12, 29, 6), blocks=[
                self.block("big", 0, night_story.OUT_CARRY, -2, 6), self.block("small", 0, night_story.OUT_DONE, -2, -1),
                self.block("bk1", 1, night_story.OUT_CARRY, -1, 6), self.block("bk2", 1, night_story.OUT_NOT_REACHED)])
        night_story.explain(story)
        key, values = story.blocks[-1].why
        self.assertEqual(key, night_story.WHY_WINDOW)
        self.assertIn("big", values["ahead"])
        self.assertIn("bk1", values["ahead"])
        self.assertNotIn("small", values["ahead"])

    def test_no_text_says_backups_wait_for_every_project(self):
        for key in ("guide.no_roots.why", "night.chip.backup_tip", "accounts.roots.tip", "daily.tip.backup",
                    "overview.night.tip", "overview.schedule.hint", "daily.tip"):
            for language, words in (("ko", ("모두 끝난 뒤", "다 끝난 뒤", "다 돈 뒤", "다 끝나고")),
                                    ("en", ("after every project", "after all project", "once every project"))):
                text = TEXTS[language][key]
                for word in words:
                    self.assertNotIn(word, text, (language, key))


if __name__ == "__main__":
    unittest.main()
