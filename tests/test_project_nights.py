"""밤 · 휴일에 거는 프로젝트 계정 전부가 어떻게 도나 (2026-12-24).

사용자 "완료 일정에도 색상 구분 · 마지막 완료일이 전부 다 오래되었음 · 차례 전에 끝났다고 하는데 동일 파일서버라고 동시에 안
돌린 건가 · 평일 밤 7x16 인데 너무 안 돌아 · 하루 한 바퀴 되나 부분은 지금 밤 휴일에 걸어 놓은 프로젝트 계정 전부가 어떻게
도느냐가 보여 줘야 함".

- `night_plan` - 실제 스캔과 같은 줄로 한 창을 채운다.
- `daily_pass` 의 계정마다 한 줄 (`Row`) - 다음 밤 · 평일 밤만 · 휴일 구간.
- `scan_overview` 의 완료 일정 - 백업은 어느 밤이든 프로젝트 뒤에, 갈래를 못 받는 계정을 말한다.
- 지난 이레에 건 세기로 돈 시간 (`loadguard.usage` · `night_story` · `error_report.strength_item`).
- 화면 - 같은 계정은 어느 카드에서나 같은 색."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import (
    config as config_module, daily_pass, error_report, i18n, loadguard, night_plan, night_story, nightly_scan,
    scan_order, scan_overview, scan_store,
)
from smvwp.scan_store import run_accounts as journal

HOUR = 3600.0
# 2026-12-24 (목) 낮 - 그날 밤 22시부터 월요일 06시까지가 성탄절 · 주말 한 구간 80시간
CHRISTMAS_EVE = datetime(2026, 12, 24, 10, 0)
# 2026-12-28 (월) 낮 - 그날 밤은 평일 밤 8시간, 다음 휴일 구간은 12-31 밤부터
MONDAY = datetime(2026, 12, 28, 10, 0)


def settings(**extra):
    made = config_module.Settings()
    made.nightly_parallel_accounts = made.weekend_parallel_accounts = 2
    made.checkpoint_workers = 16
    made.detail_scan_weekend_through = True
    for name, value in extra.items():
        setattr(made, name, value)
    return made


def account(name, volume, backup=False):
    kind = config_module.ACCOUNT_KIND_BACKUP if backup else config_module.ACCOUNT_KIND_PROJECT
    return config_module.Account(name=name, path=f"/{volume}/{name}", account_id=name, kind=kind,
                                 backup_roots=[f"/{volume}/{name}/in"] if backup else [])


def entry(name, hours, last, done=0.0, unseen=None):
    """한 바퀴에 `hours` 시간, `last` 에 마지막으로 끝냄, 이번 바퀴에 `done` 만큼 잼."""

    dirs = 100
    return SimpleNamespace(
        account_id=name, account_name=name, last_completed_at=last.isoformat() if last else None,
        baseline_done=int(dirs * done), baseline_total=dirs if done else 0, unavailable_reason=unseen,
        current_started_at=None, current_finished_at=None, working_started_at=None, previous_scan_at=None,
        current_dirs=dirs, current_measured_kb=int(hours * 1024 ** 3), current_files=int(hours * 1_000_000),
        pass_seconds=hours * HOUR, spent_seconds=hours * HOUR * done, eta_seconds=hours * HOUR * (1 - done) if done else None)


class _Volumes(unittest.TestCase):
    def setUp(self):
        i18n.set_language("ko")
        patcher = patch.object(nightly_scan.paths, "volume_key",
                               side_effect=lambda path, source=None: Path(path).parts[1])
        patcher.start()
        self.addCleanup(patcher.stop)

    def overview(self, spec, now, running=False, **extra):
        """`spec` 은 `(이름, 볼륨, 시간, 마지막 완료, [잰 몫, 백업?, 못 본 까닭])`."""

        accounts, entries = [], []
        for name, volume, hours, last, *rest in spec:
            done, backup, unseen = (list(rest) + [0.0, False, None][len(rest):])[:3]
            accounts.append(account(name, volume, backup))
            entries.append(entry(name, hours, last, done, unseen))
        config = config_module.AppConfig(settings(**extra), accounts)
        snapshot = SimpleNamespace(accounts=entries, is_running=running,
                                   pass_started_at=(now - timedelta(days=9)).isoformat())
        return scan_overview.build(snapshot, config, now=now), config

    def daily(self, spec, now, running=False, **extra):
        overview, config = self.overview(spec, now, running, **extra)
        return daily_pass.build(overview, config)


def ago(now, days, hour=3):
    return (now - timedelta(days=days)).replace(hour=hour, minute=0)


class PlanTests(unittest.TestCase):
    def fill(self, spec, hours, lanes=2, per_volume=3, then="", urgent=()):
        """`"big:v1:5 s:v2:1"` - 시간은 이 차례대로."""

        def works(text, backup=False):
            return [night_plan.Work(name, name, float(need) * HOUR, backup)
                    for name, _volume, need in (item.split(":") for item in text.split())]

        volumes = {item.split(":")[0]: item.split(":")[1] for item in f"{spec} {then}".split()}
        opens = datetime(2026, 12, 28, 22, 0)
        closes = opens + timedelta(hours=hours) if hours else None
        return night_plan.fill(opens, closes, works(spec), volumes, lanes, per_volume, works(then, True), urgent)

    def seen(self, plan):
        return [(turn.name, turn.lane, turn.start.hour, turn.end.hour, turn.finished) for turn in plan.turns]

    def test_free_lanes_take_the_next_account_like_the_real_scan(self):
        plan = self.fill("big:v1:6 a:v2:1 b:v1:2 c:v2:3", 8)
        self.assertEqual(self.seen(plan), [("big", 0, 22, 4, True), ("a", 1, 22, 23, True), ("c", 1, 23, 2, True),
                                           ("b", 1, 2, 4, True)])
        self.assertTrue(plan.complete)
        self.assertEqual((plan.span / HOUR, plan.lanes_used), (6.0, 2))

    def test_what_does_not_fit_carries_over_and_the_rest_waits(self):
        plan = self.fill("big:v1:20 huge:v2:12 later:v3:1", 8)
        self.assertEqual([turn.finished for turn in plan.turns], [False, False])
        self.assertEqual([work.name for work in plan.waiting], ["later"])
        self.assertEqual([(work.name, work.seconds / HOUR, work.resumes) for work in plan.left_works()],
                         [("big", 12.0, True), ("huge", 4.0, True), ("later", 1.0, False)])

    def test_one_volume_takes_no_more_than_the_setting(self):
        plan = self.fill("a:v1:2 b:v1:2 c:v1:2", 8, lanes=3, per_volume=2)
        self.assertEqual([turn.start.hour for turn in plan.turns], [22, 22, 0])

    def test_a_backup_takes_the_lane_a_project_left(self):
        """판 .29.5 까지는 p 가 끝나는 01시까지 기다렸고, p 가 아침까지 가면 백업은 없었다 (2026-12-30)."""

        plan = self.fill("p:v1:3 q:v2:1", 80, then="bk:v2:5")
        self.assertEqual(plan.turn_of("bk").start.hour, 23, "q 의 갈래가 비는 23시부터")
        self.assertEqual(self.fill("p:v1:9 q:v2:1", 8, then="bk:v2:5").turn_of("bk").start.hour, 23)
        self.assertIsNone(self.fill("p:v1:9 q:v2:9", 8, then="bk:v2:5").turn_of("bk"), "빈 갈래가 없다")

    def test_the_plan_and_the_real_lanes_hand_out_accounts_in_the_same_order(self):
        """화면의 예고와 실제가 같은 줄(`lane_queue`)을 쓰는가 - 같은 계정들을 실제 갈래로 돌려 견준다."""

        import concurrent.futures

        names = "a:v1:3 b:v1:1 c:v2:2 d:v3:1 e:v1:2 f:v2:1"
        plan = self.fill(names, None, lanes=2, per_volume=2, urgent={"a", "b"})
        clock = {"now": 0.0}
        finish = {}
        order = []
        items = [account(*item.split(":")[:2]) for item in names.split()]
        need = {item.split(":")[0]: float(item.split(":")[2]) for item in names.split()}

        def launch(lane, _turn, item):
            order.append((item.name, lane))
            future = concurrent.futures.Future()
            finish[future] = clock["now"] + need[item.name]
            future.item = item
            return future

        def wait(pending, timeout=None, return_when=None):
            soonest = min(pending, key=lambda future: finish[future])
            clock["now"] = finish[soonest]
            soonest.set_result(nightly_scan.AccountOutcome(soonest.item.account_id, soonest.item.name, "done", 1))
            return {soonest}, set()

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(nightly_scan, "volumes_of",
                             return_value={item.account_id: item.path.split("/")[1] for item in items}), \
                patch.object(nightly_scan.concurrent.futures, "wait", side_effect=wait):
            nightly_scan._run_lanes(Path(tmp), items, 2, 2, launch, lambda: False, lambda: False, [],
                                    urgent={"a", "b"})
        self.assertEqual(order, [(turn.name, turn.lane) for turn in plan.turns])


class RowTests(_Volumes):
    """'하루 한 바퀴 되나' 의 계정마다 한 줄."""

    def rows(self, daily):
        return {row.name: row for row in daily.rows}

    def chips(self, daily, window):
        return [text for text, _tip, _kind in daily_pass.window_chips(daily, window, CHRISTMAS_EVE)]

    def test_every_project_account_has_a_line_done_or_not(self):
        """이번 바퀴를 이미 끝낸 계정도 밤마다 다시 돈다 - 완료 일정에는 안 나와도 여기에는 다 있다."""

        daily = self.daily([
            ("half", "v1", 10, ago(CHRISTMAS_EVE, 8), 0.5), ("old", "v2", 4, ago(CHRISTMAS_EVE, 8)),
            ("fresh", "v3", 2, ago(CHRISTMAS_EVE, 1)), ("gone", "v4", 2, ago(CHRISTMAS_EVE, 3), 0.0, False, "missing"),
            ("bk", "v5", 3, ago(CHRISTMAS_EVE, 1), 0.0, True)], CHRISTMAS_EVE)
        self.assertEqual([row.name for row in daily.rows], ["half", "old", "fresh", "gone"], "백업은 이 표에 없다")
        rows = self.rows(daily)
        self.assertEqual(rows["half"].turn.seconds, 5 * HOUR, "하다 만 계정은 남은 만큼")
        self.assertEqual((rows["half"].turn.lane, rows["old"].turn.lane, rows["fresh"].turn.lane), (0, 1, 1))
        self.assertTrue(rows["gone"].unseen)
        self.assertEqual(daily_pass.result_chip(rows["gone"], daily.next)[1], "unseen")
        # 걸 프로젝트가 없는 빈 갈래에서 백업이 이어 돈다 (half 가 끝난 03시) - 갈래 그림에는 있다
        self.assertEqual(daily.next.plan.turn_of("bk").start, datetime(2026, 12, 25, 3, 0))

    def test_tonight_is_the_eighty_hour_holiday_stretch_and_the_weeknight_is_next_to_it(self):
        daily = self.daily([("a", "v1", 12, ago(CHRISTMAS_EVE, 8)), ("b", "v2", 3, ago(CHRISTMAS_EVE, 8)),
                            ("c", "v3", 7, ago(CHRISTMAS_EVE, 8))], CHRISTMAS_EVE)
        self.assertEqual((daily.next.opens, daily.next.closes, daily.next.holiday),
                         (datetime(2026, 12, 24, 22), datetime(2026, 12, 28, 6), True))
        self.assertEqual(self.chips(daily, daily.next), ["3개 모두 끝 · 10:00"])
        self.assertEqual((daily.weeknight.opens, daily.weeknight.holiday), (datetime(2026, 12, 28, 22), False))
        self.assertEqual(self.chips(daily, daily.weeknight), ["3개 중 1개 끝", "2개 다음 밤에 이어서"])
        self.assertEqual({row.name: row.night_number for row in daily.rows}, {"a": 2, "b": 1, "c": 2})
        self.assertIn("휴일 구간", daily_pass.window_name(daily.next, CHRISTMAS_EVE, True))

    def test_a_weeknight_says_who_does_not_get_a_lane(self):
        daily = self.daily([("a", "v1", 12, ago(MONDAY, 8)), ("b", "v2", 9, ago(MONDAY, 7)),
                            ("c", "v3", 1, ago(MONDAY, 6))], MONDAY)
        rows = self.rows(daily)
        self.assertIsNone(rows["c"].turn)
        self.assertEqual(daily_pass.result_chip(rows["c"], daily.next), ("차례 못 옴", "tier_alert"))
        self.assertEqual(daily_pass.when_text(rows["c"], daily.next), "-")
        self.assertEqual(daily_pass.result_chip(rows["a"], daily.next), ("67% 까지 · 이어서", "tier_warn"))
        self.assertEqual(daily.holiday.opens, datetime(2026, 12, 31, 22), "신정 구간")
        self.assertTrue(rows["c"].holiday.finished)

    def test_an_account_done_in_this_window_is_not_run_again(self):
        """연휴 구간은 한 번으로 친다 (`nightly_scan._skip_done_tonight`) - 이미 끝냈다고 말한다."""

        now = datetime(2026, 12, 25, 1, 0)
        daily = self.daily([("a", "v1", 5, datetime(2026, 12, 24, 23, 30)), ("b", "v2", 5, ago(now, 8), 0.4)], now,
                           running=True)
        rows = self.rows(daily)
        self.assertTrue(daily.next.running)
        self.assertEqual((rows["a"].turn, rows["a"].done_at), (None, datetime(2026, 12, 24, 23, 30)))
        self.assertEqual(daily_pass.result_chip(rows["a"], daily.next), ("이미 끝냄 23:30", "tier_normal"))
        self.assertEqual(rows["b"].turn.start, now)
        self.assertEqual(self.chips(daily, daily.next), ["2개 모두 끝 · 04:00"])

    def test_accounts_that_never_fit_in_two_weeks_of_nights_say_so(self):
        daily = self.daily([("huge", "v1", 200, ago(MONDAY, 8))], MONDAY)
        self.assertIsNone(daily.rows[0].night_number)
        self.assertEqual(daily_pass.weeknight_chip(daily.rows[0]), ("14밤 넘게", "tier_emergency"))

    def test_more_lanes_are_only_asked_for_when_they_help(self):
        """상한에 막힌 줄이 있어도, 마지막에 끝나는 것이 큰 계정 하나면 갈래를 늘려도 그대로다."""

        big = self.daily([("big", "v1", 20, ago(MONDAY, 8)), ("a", "v2", 5, ago(MONDAY, 8)),
                          ("b", "v3", 5, ago(MONDAY, 8))], MONDAY)
        self.assertEqual([key for key, _text, _tip in big.levers], ["one_account"])
        many = self.daily([(name, f"v{name}", 6, ago(MONDAY, 8)) for name in "abcd"], MONDAY)
        key, text, tip = many.levers[0]
        self.assertEqual((key, text), ("parallel", "동시 볼륨 2 → 4"))
        self.assertIn("12시간 → 6시간", tip)


class ScheduleTests(_Volumes):
    """완료 일정 - 실제 스캔과 같은 줄, 백업은 걸 프로젝트가 없는 빈 갈래에서."""

    def test_same_volume_accounts_run_together_on_a_holiday_too(self):
        """판 .23.3 까지 휴일은 한 볼륨에 하나씩이었다."""

        overview, _config = self.overview([("a", "v1", 6, ago(CHRISTMAS_EVE, 9)), ("b", "v1", 6, ago(CHRISTMAS_EVE, 9))],
                                          CHRISTMAS_EVE)
        self.assertEqual([(slot.name, slot.lane, slot.start.hour) for slot in overview.nights[0].slots],
                         [("a", 0, 22), ("b", 1, 22)])
        self.assertTrue(overview.nights[0].holiday)

    def test_backups_follow_the_projects_on_any_night(self):
        """2026-12-29 사용자 "평일 밤도 장비를 놀게 할 필요 없으니" - 판 .26.2 까지 평일 밤 예고에는 백업이 없었다."""

        spec = [("a", "v1", 3, ago(MONDAY, 9)), ("b", "v3", 1, ago(MONDAY, 9)),
                ("bk", "v2", 2, ago(MONDAY, 9), 0.0, True)]
        weeknight, _config = self.overview(spec, MONDAY)
        holiday, _config = self.overview([(name, volume, hours, ago(CHRISTMAS_EVE, 9), *rest)
                                          for name, volume, hours, _last, *rest in spec], CHRISTMAS_EVE)
        for overview in (weeknight, holiday):
            self.assertEqual([[(slot.name, slot.backup) for slot in night.slots] for night in overview.nights],
                             [[("a", False), ("b", False), ("bk", True)]])
            _big, small, then = overview.nights[0].slots
            self.assertEqual((then.start, then.lane), (small.end, small.lane), "먼저 끝난 프로젝트의 갈래에서")
        self.assertEqual(weeknight.finish_at, datetime(2026, 12, 29, 1, 0))

    def test_only_backups_left_go_in_the_next_night(self):
        overview, _config = self.overview([("a", "v1", 2, ago(MONDAY, 1)), ("bk", "v2", 2, ago(MONDAY, 9), 0.0, True)],
                                          MONDAY)
        self.assertEqual([[slot.name for slot in night.slots] for night in overview.nights], [["bk"]])
        self.assertEqual(overview.finish_at, datetime(2026, 12, 29, 0, 0))

    def test_a_backup_without_a_location_is_no_part_of_the_pass(self):
        """담기는 위치가 없으면 재지 않는다 - 예고에 끼지 않고, 끝 예상을 붙잡지도 않고, 경로를 못 본 것이라 하지도 않는다."""

        rootless = account("bk", "v2", backup=True)
        rootless.backup_roots = []
        entries = [entry("a", 2, ago(MONDAY, 9)), entry("bk", 2, ago(MONDAY, 400))]
        snapshot = SimpleNamespace(accounts=entries, is_running=False, pass_started_at=None)
        overview = scan_overview.build(
            snapshot, config_module.AppConfig(settings(), [account("a", "v1"), rootless]), now=MONDAY)
        self.assertEqual([[slot.name for slot in night.slots] for night in overview.nights], [["a"]])
        self.assertEqual([item.name for item in overview.remaining], ["a"])
        self.assertEqual(overview.pass_started_at, ago(MONDAY, 9), "바퀴 시작도 재는 계정으로만")
        backup = next(item for item in overview.accounts if item.name == "bk")
        self.assertEqual(scan_overview.progress_text(backup), "재지 않음")
        self.assertEqual(scan_overview.next_text(backup, overview), "담기는 위치 없음")
        self.assertEqual(scan_overview.home_chip(backup, overview), ("재지 않음", "unseen", "담기는 위치 없음"))

    def test_a_night_names_who_gets_no_lane(self):
        overview, _config = self.overview([(name, f"v{name}", 10, ago(MONDAY, 9)) for name in "abc"], MONDAY)
        first = overview.nights[0]
        self.assertEqual((len(first.slots), first.waiting), (2, ["c"]))
        self.assertEqual([(text, kind) for text, kind, _tip in scan_overview.night_chips(first)],
                         [("끝나는 계정 없음", "soft"), ("2개 이어서", "tier_warn"), ("1개 차례 못 옴", "tier_alert")])
        self.assertEqual([slot.name for slot in overview.nights[1].slots], ["a", "b", "c"], "이어서부터, 그다음 c")


class AgeLevelTests(unittest.TestCase):
    def test_older_is_redder(self):
        i18n.set_language("ko")
        now = datetime(2026, 12, 24, 10, 0)
        seen = [scan_overview.age_level(now - timedelta(days=days), now) for days in (0, 1, 2, 3, 4, 6, 7, 30)]
        self.assertEqual([kind for _text, kind in seen], ["tier_normal"] * 2 + ["tier_warn"] * 2
                         + ["tier_alert"] * 2 + ["tier_emergency"] * 2)
        self.assertEqual((seen[0][0], seen[6][0]), ("오늘", "7일 전"))
        self.assertEqual(scan_overview.age_level(None, now)[1], "tier_emergency")


class StrengthTests(unittest.TestCase):
    """건 세기로 얼마나 돌았나 - 옛 판의 밤들도 그 기록으로 센다."""

    def setUp(self):
        i18n.set_language("ko")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name)
        self.start = datetime.now(timezone.utc) - timedelta(hours=10)
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "r1", "cron")
            scan_store.record_parallelism(conn, "r1", 7, False, mode="night")
            conn.execute("UPDATE scan_runs SET started_at = ?, ended_at = ?, status = 'paused' WHERE run_id = 'r1'",
                         (self.start.isoformat(), (self.start + timedelta(hours=8)).isoformat()))
            journal.plan(conn, "r1", [
                journal.PlanRow(name, name, position, 0, journal.LANE_OPEN, "v", journal.SHARE_PROJECT,
                                scan_order.REASON_AGE, False) for position, name in enumerate(("a", "b"))])
            conn.execute("UPDATE scan_run_accounts SET lane = 0, status = 'interrupted', started_at = ?, ended_at = ? "
                         "WHERE account_id = 'a'",
                         (self.start.isoformat(), (self.start + timedelta(hours=8)).isoformat()))
            conn.commit()

    def record(self, *steps):
        path = loadguard.journal_path(self.data_dir, "m1")
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            for minute, kind, fields in steps:
                handle.write(json.dumps({"at": (self.start + timedelta(minutes=minute)).isoformat(), "run_id": "r1",
                                         "mode": "night", "top": "7x16", "kind": kind, **fields}) + "\n")

    def slow_night(self):
        self.record((1, "hold", {"level": "7x16", "letters": "r", "reasons": ["NFS 왕복 6.5ms (쉴 때 0.6ms)"]}),
                    (2, "down", {"from": "7x16", "to": "1x16"}))

    def test_a_lowered_night_says_why_accounts_were_not_reached(self):
        """'차례 전에 끝남' 의 까닭이 '앞 계정이 시간을 썼다' 로만 나와, 세기가 내려간 것은 안 보였다."""

        self.slow_night()
        story = night_story.load(self.data_dir)
        key, values = {block.name: block for block in story.blocks}["b"].why
        self.assertEqual(key, night_story.WHY_GUARD)
        self.assertEqual((values["top"], values["share"], values["level"]), ("7x16", "0", "1x16"))
        self.assertEqual(values["ahead"], "a 8h00m")
        self.assertIn("1x16", i18n.t(f"night.why.{key}", **values))
        self.assertAlmostEqual(story.week.lowered, 478 * 60, delta=5)

    def test_a_night_as_set_keeps_the_plain_reason(self):
        story = night_story.load(self.data_dir)
        self.assertEqual({block.name: block for block in story.blocks}["b"].why[0], night_story.WHY_WINDOW)
        self.assertEqual(story.week.full_share, 1.0)
        self.assertIsNone(error_report.strength_item(self.data_dir), "잘 돌았으면 오류 보고에 말하지 않는다")

    def test_the_report_explains_a_week_below_the_set_strength(self):
        """오류가 아니라서 어디에도 안 남던 것 - 오류 보고 창과 '리포트 복사' 에 한 건으로."""

        self.slow_night()
        item = error_report.strength_item(self.data_dir)
        text = error_report.report_text([item])
        for part in ("밤 스캔이 건 세기로 돌지 못함", "7x16 그대로 0.0시간 (0%)", "낮춘 세기 1x16 로 8.0시간", "1번 - NFS 왕복",
                     "NFS 왕복 6.5ms (쉴 때 0.6ms)", "2026.12.24.1"):
            self.assertIn(part, text)
        self.assertEqual(item.level, "W")
        ordered = error_report.ordered([error_report.Item(code="E-1", last=datetime.now()), item])
        self.assertIs(ordered[0], item)

    def test_the_run_remembers_its_thread_count(self):
        with scan_store.session(self.data_dir) as conn:
            scan_store.record_parallelism(conn, "r1", 7, False, mode="night", threads=16)
        self.assertEqual(night_story.load(self.data_dir).usage.top, "7x16")

    def test_without_nights_there_is_nothing_to_say(self):
        with scan_store.session(self.data_dir) as conn:
            conn.execute("UPDATE scan_runs SET mode = 'day'")
            conn.commit()
        self.assertIsNone(night_story.load(self.data_dir).week)
        self.assertEqual(daily_pass.strength_chips(None), ([], ""))


try:
    from smvwp.qt.QtCore import Qt
    HAVE_QT = True
except Exception:  # pragma: no cover - Qt 없는 곳에서는 화면 시험만 건너뛴다
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class PageTests(_Volumes):
    SPEC = [("p1", "v1", 12, ago(MONDAY, 9), 0.3), ("p2", "v2", 9, ago(MONDAY, 9)), ("p3", "v3", 2, ago(MONDAY, 9)),
            ("p4", "v1", 1, ago(MONDAY, 1))]

    def setUp(self):
        super().setUp()
        from tests.test_gui_smoke import _app
        from smvwp.gui.overview_page import OverviewPage

        _app()
        self.page = OverviewPage()
        self.addCleanup(self.page.deleteLater)
        self.page.resize(1400, 900)

    def show(self, spec=None, now=MONDAY, **extra):
        overview, config = self.overview(spec or self.SPEC, now, **extra)
        self.page.show_overview(overview, config.settings, config)
        return overview

    def daily_colors(self):
        from smvwp.gui import overview_page as module

        table = self.page.daily_table
        return {table.item(row, module.D_ACCOUNT).text(): table.item(row, module.D_ACCOUNT).data(Qt.DecorationRole)
                for row in range(table.rowCount())}

    def test_an_account_has_one_color_on_every_card_and_every_night(self):
        """예전 완료 일정은 밤마다 파랑 넷을 처음부터 돌려 써, 같은 색이 밤마다 다른 계정이었다."""

        self.show()
        from smvwp.gui import theme

        expected = dict(zip(("p1", "p2", "p3", "p4"), theme.ACCOUNT_COLORS))
        self.assertEqual({name: color.name() for name, color in self.daily_colors().items()}, expected)
        self.assertGreater(len(self.page.night_boxes), 1)
        for box in self.page.night_boxes:
            for span in box.bar.spans():
                self.assertEqual(str(span.color), expected[span.name])
        for span in self.page.daily_chart.spans():
            self.assertEqual(str(span.color), expected[span.name])

    def test_the_finish_schedule_marks_each_account_done_or_carried_over(self):
        self.show()
        first = self.page.night_boxes[0]
        self.assertEqual([chip.text() for chip in first.summary], ["끝나는 계정 없음", "2개 이어서", "1개 차례 못 옴"])
        self.assertEqual([(chip.text(), chip.kind) for chip in first.results], [("이어서", "tier_warn")] * 2)
        self.assertEqual({span.lane for span in first.bar.spans()}, {0, 1}, "갈래마다 한 줄 - 겹쳐 칠하지 않는다")

    def test_the_table_has_every_project_and_its_night(self):
        from smvwp.gui import overview_page as module
        from smvwp.gui.overview_widgets import Chip

        self.show()
        table = self.page.daily_table
        self.assertEqual(table.rowCount(), 4, "이번 바퀴를 끝낸 p4 까지")
        texts = [[table.item(row, column).text() if table.item(row, column) else
                  table.cellWidget(row, column).findChild(Chip).text() for column in range(table.columnCount())]
                 for row in range(table.rowCount())]
        self.assertEqual(texts[0], ["p1", "12.0 TB · 1,200만개", "9일 전", "12시간", "갈래 1 · 22:00 → 06:00",
                                    "97% 까지 · 이어서", "2밤째", "v1"])
        self.assertEqual(texts[2][4:6], ["-", "차례 못 옴"])
        self.assertEqual([row[0] for row in texts], ["p1", "p2", "p3", "p4"])
        self.assertFalse(self.page.daily_chart.isHidden())
        name, when, chips = self.page.daily_windows[0]
        self.assertEqual((name.text(), when.text()), ("오늘 밤", "12/28(월) 22:00 → 12/29(화) 06:00 · 8시간"))
        self.assertEqual(chips.itemAt(0).widget().text(), "2갈래 × 16")
        self.assertEqual(self.page.daily_windows[1][0].text(), "휴일 구간이면")
        picked = []
        self.page.account_selected.connect(picked.append)
        table.selectRow(1)
        self.assertEqual(picked, ["p2"])
        self.assertEqual(module.DAILY_COLUMN_KEYS[module.D_LAST], "daily.col.last")

    def test_the_ninth_account_gets_the_same_hue_with_stripes(self):
        """색은 여덟뿐이다 - 지어내지 않고 빗금으로 가른다."""

        from smvwp.gui import theme

        colors = list(theme.account_colors([f"a{index}" for index in range(18)]).values())
        self.assertEqual([color.hatched for color in colors], [False] * 8 + [True] * 8 + [False] * 2)
        self.assertEqual(str(colors[8]), str(colors[0]))
        self.assertEqual({str(color) for color in colors[16:]}, {theme.ACCOUNT_OTHER})
        self.show([(f"p{index:02d}", f"v{index}", 1, ago(MONDAY, 9)) for index in range(10)])
        from smvwp.qt.QtGui import QColor, QPixmap

        kinds = [type(mark) for mark in self.daily_colors().values()]
        self.assertEqual((kinds.count(QColor), kinds.count(QPixmap)), (8, 2))

    def test_the_real_strength_of_the_last_week_is_next_to_the_estimate(self):
        story = night_story.Story("r1", "night", "paused", MONDAY - timedelta(hours=12), MONDAY - timedelta(hours=4))
        story.week = loadguard.Usage(top="7x16", seconds={"7x16": 0.4 * HOUR, "1x16": 7 * HOUR, "held": 0.6 * HOUR},
                                     full=0.4 * HOUR, runs=1)
        self.show()
        self.page.show_night(story)
        row = self.page.daily_strength
        texts = [row.itemAt(index).widget().text() for index in range(row.count()) if row.itemAt(index).widget()]
        self.assertEqual(texts, ["지난 이레 밤 · 주말 8시간, 실제로 돈 세기", "건 세기 7x16 그대로 5%",
                                 "낮춘 세기 7시간 · 주로 1x16", "멈춤 36분"])
        self.assertEqual(row.itemAt(1).widget().kind, "tier_alert")

    def test_the_charts_paint(self):
        self.show()
        for chart in (self.page.daily_chart, self.page.night_boxes[0].bar):
            chart.resize(700, chart.height())
            image = chart.grab().toImage()
            span = chart.spans()[0]
            rect = chart.rect_of(span)
            self.assertEqual(image.pixelColor(int(rect.right()) - 14, int(rect.center().y())).name(), str(span.color))

    def test_both_languages(self):
        for language in ("en", "ko"):
            i18n.set_language(language)
            self.show()
            self.page.retranslate()
            from smvwp.qt.QtWidgets import QLabel

            for label in self.page.cards["daily"].findChildren(QLabel) + self.page.cards["schedule"].findChildren(QLabel):
                self.assertNotRegex(label.text(), r"^(daily|overview)\.", language)


if __name__ == "__main__":
    unittest.main()
