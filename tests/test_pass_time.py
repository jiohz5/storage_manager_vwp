"""한 바퀴에 실제로 든 시간과 남은 시간 (`pass_time`, 2026-12-24, 판 .24.3).

사용자 "상세 스캔 현황에서 저런 수십 테라바이트의 프로젝트 계정이 1분 · 1시간 완료라는 게 이해가 안 됨" - '한 바퀴' 가
`폴더 하나에 걸린 시간의 중앙값 x 폴더 수` 라, 큰 폴더 몇 개가 시간을 다 쓰는 계정은 몇 시간이 몇 분으로 나왔다.

- 끝낸 때들의 간격을 더한 것이 실제로 든 시간인가 (밤이 바뀐 간격은 빼고).
- 남은 시간이 폴더 수가 아니라 지난 바퀴에 그 폴더들에 든 시간인가.
- 상태 · 요약 · 결과 파일 · 화면까지 그 값이 가나.
- 이어서 끝낸 계정이 '끝냄 · 1분' 이 아니라 바퀴 전체를 말하나."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import (
    config as config_module, daily_pass, formatting, i18n, night_story, nightly_scan, pass_time, run_history,
    scan_digest, scan_overview, scan_status, scan_store, scan_view,
)
from smvwp.scan_store import run_accounts as journal
from tests.support import round_of
from tests.test_gui_smoke import _app

START = datetime(2026, 12, 21, 22, 0).astimezone(timezone.utc)      # 이 장비의 22시
HOUR = 3600.0


def finishes(durations, start=START, prefix="/p"):
    """폴더마다 걸린 초 -> `[(경로, 끝낸 때)]` - 한 갈래가 하나씩."""

    out, at = [], start
    for index, seconds in enumerate(durations):
        at += timedelta(seconds=seconds)
        out.append((f"{prefix}/d{index:03d}", at.isoformat()))
    return out


# 큰 run 스물하나가 14분씩, 나머지 작은 폴더 이백 개가 0.3초씩 - 다섯 시간 남짓.
SKEWED = [0.3] * 100 + [840.0] * 21 + [0.3] * 100


class MeasureTests(unittest.TestCase):
    def test_a_few_big_folders_among_many_small_ones(self):
        """사용자가 본 '1분' - 예전 셈(중앙값 x 폴더 수)과 실제."""

        rows = finishes(SKEWED)
        real = sum(SKEWED)
        whole = pass_time.measure(rows)
        self.assertAlmostEqual(whole.seconds, real, delta=real * 0.02)
        self.assertEqual((whole.folders, whole.stretches, whole.rough), (221, 1, False))
        old = median(SKEWED[-30:]) * len(SKEWED)
        self.assertLess(old, 90, "예전 셈은 1분 남짓이었다")
        self.assertEqual(formatting.length_text(whole.seconds), "4시간 56분")

    def test_the_hours_between_nights_are_not_counted(self):
        """06시에 멈췄다 22시에 잇는다 - 폴더 하나는 예산(15분)을 못 넘으니, 그보다 긴 간격은 재던 때가 아니다."""

        rows = finishes([600.0] * 48) + finishes([600.0] * 12, START + timedelta(days=1), "/p/later")
        whole = pass_time.measure(rows)
        self.assertAlmostEqual(whole.seconds, 60 * 600.0)
        self.assertEqual(whole.stretches, 2, "두 번에 나눠")

    def test_a_pause_by_the_guard_is_not_counted_but_is_not_another_night(self):
        rows = finishes([600.0, 600.0, 600.0]) + finishes([600.0] * 3, START + timedelta(seconds=1800 + 3000), "/q")
        whole = pass_time.measure(rows)
        self.assertAlmostEqual(whole.seconds, 6 * 600.0)
        self.assertEqual(whole.stretches, 1)

    def test_the_budget_of_a_folder_decides_what_is_a_gap(self):
        """폴더 예산을 늘려 둔 곳 (설정 `detail_task_timeout_seconds`) 은 긴 간격도 재던 때다."""

        rows = finishes([2400.0] * 5)
        self.assertAlmostEqual(pass_time.measure(rows, budget=3600).seconds, 5 * 2400.0)
        self.assertTrue(pass_time.measure(rows, budget=900).rough)

    def test_without_any_interval_it_is_bounded_by_the_budget(self):
        """폴더 하나짜리 계정 - 얼마 걸렸는지 모르지만 예산을 넘지는 않는다."""

        whole = pass_time.measure(finishes([5.0]))
        self.assertEqual((whole.seconds, whole.rough), (900.0, True))
        nothing = pass_time.measure([("/p", None), ("/q", "언제")])
        self.assertEqual((nothing.seconds, nothing.folders), (0.0, 0))


class LeftTests(unittest.TestCase):
    def setUp(self):
        #  /p/a 1분 · /p/big 은 15분에 쪼개져 조각 셋이 10분씩 · /p/z 2분
        self.last = pass_time.measure([(path, (START + timedelta(minutes=at)).isoformat()) for path, at in (
            ("/p/first", 1), ("/p/a", 2), ("/p/big", 17), ("/p/z", 19), ("/p/big/x", 29), ("/p/big/y", 39), ("/p/big/w", 49))])

    def left(self, pending, so_far=()):
        return pass_time.left_seconds(self.last, pending, pass_time.measure(so_far))

    def test_it_is_the_time_those_folders_took_last_time(self):
        self.assertAlmostEqual(self.left(["/p/a", "/p/z"]), 3 * 60.0)
        self.assertAlmostEqual(self.left(["/p/big"]), (15 + 30) * 60.0, msg="쪼개 잰 조각까지")
        self.assertAlmostEqual(self.left(["/p/big/x", "/p/big/y/"]), 20 * 60.0)

    def test_pieces_of_a_folder_that_was_not_split_last_time_count_once(self):
        """이번에는 느려서 /p/z 가 쪼개졌다 - 조각이 몇이든 지난번 그 폴더에 든 2분."""

        self.assertAlmostEqual(self.left([f"/p/z/{name}" for name in "abcde"]), 2 * 60.0)

    def test_a_new_folder_takes_the_average(self):
        self.assertAlmostEqual(self.left(["/p/new"]), self.last.mean)

    def test_the_big_ones_left_behind_are_most_of_the_time(self):
        """작은 폴더를 다 재 폴더 수로는 90% - 시간으로는 이제 시작이다."""

        last = pass_time.measure(finishes(SKEWED))
        order = finishes(SKEWED)
        small = [row for row, seconds in zip(order, SKEWED) if seconds < 1]
        big = [row[0] for row, seconds in zip(order, SKEWED) if seconds > 1]
        so_far = pass_time.measure([(path, (START + timedelta(seconds=0.3 * index)).isoformat())
                                    for index, (path, _at) in enumerate(small)])
        left = pass_time.left_seconds(last, big, so_far)
        self.assertAlmostEqual(left, 21 * 840.0, delta=60)
        self.assertGreater(len(small) / len(SKEWED), 0.9)
        self.assertLess(pass_time.share_done(so_far, left), 0.01)

    def test_the_first_pass_goes_by_its_own_average(self):
        so_far = finishes([60.0] * 5)
        self.assertAlmostEqual(pass_time.left_seconds(None, ["/p/a", "/p/b"], pass_time.measure(so_far)), 120.0)
        self.assertIsNone(pass_time.left_seconds(None, ["/p/a"], pass_time.measure([])), "근거가 없으면 모른다")
        self.assertEqual(pass_time.left_seconds(None, [], pass_time.measure([])), 0.0)
        self.assertIsNone(pass_time.share_done(pass_time.PassTime(), None))


class _Scanned(unittest.TestCase):
    """끝낸 바퀴 하나가 든 자료 폴더 - 폴더마다 걸린 시간은 `SKEWED`."""

    def setUp(self):
        i18n.set_language("ko")
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.config = config_module.load_config(self.data_dir)
        self.account = config_module.add_account(self.config, "PROJ_TITAN", "/p", require_exists=False)
        self.account_id = self.account.account_id
        self.rows = finishes(SKEWED)
        with scan_store.session(self.data_dir) as conn:
            self.store(conn, 1, self.rows)
            for path, _at in self.rows:
                scan_store.save_tree_entries(conn, self.account_id, 1, [(path, 300 * 1024 ** 2)], path,
                                             details={path: {"files": 80_000}})
            scan_store.mark_generation_completed(conn, self.account_id, 1, completed_at=self.rows[-1][1])

    def store(self, conn, generation, rows, status="done"):
        conn.executemany(
            "INSERT INTO scan_checkpoints (account_id, kind, generation, path, depth, status, size_kb, scanned_at) "
            "VALUES (?, 'baseline', ?, ?, 0, ?, 1, ?)",
            [(self.account_id, generation, path, status, at) for path, at in rows])
        conn.commit()

    def snapshot(self, cache=None):
        return scan_status.get_status_snapshot(self.data_dir, self.config, cache=cache)

    def overview(self):
        return scan_overview.build(self.snapshot(), self.config, now=datetime(2026, 12, 24, 11, 0))


class StatusTests(_Scanned):
    def test_the_status_carries_what_the_pass_really_took(self):
        entry, = self.snapshot().accounts
        self.assertAlmostEqual(entry.pass_seconds, sum(SKEWED), delta=400)
        self.assertEqual((entry.pass_stretches, entry.pass_rough, entry.current_files), (1, False, 221 * 80_000))
        self.assertAlmostEqual(entry.seconds_per_dir * entry.current_dirs, entry.pass_seconds,
                               msg="옛 판의 창이 곱해도 맞는 시간")
        self.assertIsNone(entry.eta_seconds)
        self.assertEqual(entry.spent_seconds, 0.0)

    def test_the_daily_card_says_hours_not_a_minute(self):
        """64.7 TB 계정이 '1분' 으로 나왔다."""

        overview = self.overview()
        item, = overview.accounts
        self.assertAlmostEqual(item.full_seconds, sum(SKEWED), delta=400)
        self.assertFalse(item.guessed)
        row, = daily_pass.build(overview, self.config).rows
        self.assertEqual((daily_pass.need_text(row), daily_pass.size_text(row)), ("4시간 56분", "64.7 TB · 1,768만개"))
        tip = daily_pass.row_tip(row, daily_pass.build(overview, self.config))
        for part in ("크기 64.7 TB · 파일 1,768만개", "지난 바퀴를 재는 데 실제로 든 시간 (12/21 22:00 ~ 12/22 02:5",
                     "1초에 파일 994개꼴"):
            self.assertIn(part, tip)

    def test_an_unfinished_pass_is_measured_by_the_folders_left(self):
        small = [path for (path, _at), seconds in zip(self.rows, SKEWED) if seconds < 1]
        big = [path for (path, _at), seconds in zip(self.rows, SKEWED) if seconds > 1]
        with scan_store.session(self.data_dir) as conn:
            self.store(conn, 2, [(path, (START + timedelta(days=2, seconds=index)).isoformat())
                                 for index, path in enumerate(small)])
            self.store(conn, 2, [(path, None) for path in big], "pending")
        entry, = self.snapshot().accounts
        self.assertAlmostEqual(entry.eta_seconds, 21 * 840.0, delta=60)
        self.assertAlmostEqual(entry.spent_seconds, 200.0, delta=5)
        item, = self.overview().accounts
        self.assertEqual((item.state, item.done_dirs, item.total_dirs), (scan_overview.DOING, 200, 221))
        self.assertLess(item.fraction, 0.02, "폴더로는 90% 인데 시간으로는 이제 시작")

    def test_folders_that_were_split_are_not_waited_for(self):
        """쪼갠 폴더는 조각들로 대신한다 - 넣어 세면 다 재도 100% 가 안 됐다."""

        with scan_store.session(self.data_dir) as conn:
            self.store(conn, 2, [("/p/big", START.isoformat())], "split")
            self.store(conn, 2, [("/p/big/a", (START + timedelta(minutes=5)).isoformat())])
            self.store(conn, 2, [("/p/big/b", None)], "pending")
        entry, = self.snapshot().accounts
        self.assertEqual((entry.baseline_done, entry.baseline_total), (1, 2))

    def test_the_summary_of_one_account_tells_the_same_time_and_progress(self):
        """'처음 잰 때부터 끝낸 때까지 28시간' 만 말하던 카드 - 밤을 건너면 실제로 잰 시간보다 훨씬 길다."""

        _app()
        from smvwp.gui.summary_page import SummaryPage

        page = SummaryPage()
        self.addCleanup(page.deleteLater)

        def card():
            page.show_digest(scan_digest.build(self.snapshot(), self.config.settings, self.account_id), "/p")
            return page.card_run.detail.text(), " ".join(page.card_run.chip_texts())

        self.assertEqual(card(), ("재는 데 4시간 56분", ""))
        late = START + timedelta(days=1)
        with scan_store.session(self.data_dir) as conn:         # 마지막 여섯 폴더는 다음 날 밤에 (14분씩)
            for index in range(6):
                conn.execute("UPDATE scan_checkpoints SET scanned_at = ? WHERE path = ?",
                             ((late + timedelta(minutes=14 * (index + 1))).isoformat(), f"/p/d{215 + index:03d}"))
            small = [path for (path, _at), seconds in zip(self.rows, SKEWED) if seconds < 1]
            big = [path for (path, _at), seconds in zip(self.rows, SKEWED) if seconds > 1]
            self.store(conn, 2, [(path, (START + timedelta(days=2, seconds=index)).isoformat())
                                 for index, path in enumerate(small)])
            self.store(conn, 2, [(path, None) for path in big], "pending")
        text, chips = card()
        self.assertRegex(text, r"^재는 데 6시간 \d+분 · 2번에 나눠 25시간 23분에 걸쳐$")
        self.assertEqual(chips, "이번 바퀴 1%", "폴더로는 90% 인데 시간으로는 이제 시작")

    def test_the_result_file_keeps_it(self):
        scan_view.write(self.data_dir, self.config)
        entry, = scan_view.read(self.data_dir, self.config).accounts
        self.assertAlmostEqual(entry.pass_seconds, sum(SKEWED), delta=400)
        self.assertEqual(entry.current_files, 221 * 80_000)


class JustUpdatedTests(_Scanned):
    """새 판의 창이 옛 판이 남긴 결과 파일을 읽는 몇 분 (`setup_cron.csh` 의 준비가 뒤에서 도는 동안) - 그 파일에는 한 바퀴의
    시간이 없고 남은 시간은 예전 셈이다."""

    def read_old_file(self):
        scan_view.write(self.data_dir, self.config)
        path = scan_view.view_path(self.data_dir)
        payload = json.loads(path.read_text(encoding="utf-8"))
        for row in payload["snapshot"]["accounts"]:
            for key in ("pass_seconds", "pass_rough", "pass_stretches", "current_files", "spent_seconds"):
                del row[key]
            row["eta_seconds"] = 26.0
        path.write_text(json.dumps(payload), encoding="utf-8")
        snapshot = scan_view.read(self.data_dir, self.config)
        self.assertIsNotNone(snapshot)
        return snapshot

    def test_the_period_stands_in_until_the_time_is_counted(self):
        overview = scan_overview.build(self.read_old_file(), self.config, now=datetime(2026, 12, 24, 11, 0))
        item, = overview.accounts
        self.assertAlmostEqual(item.full_seconds, sum(SKEWED), delta=400)
        self.assertEqual((item.guessed, item.borrowed), (True, False))
        self.assertEqual(scan_overview.pass_facts(item), [], "실제로 든 시간이라 하지 않는다")
        daily = daily_pass.build(overview, self.config)
        self.assertEqual(daily_pass.need_text(daily.rows[0]), "4시간 55분 (어림)")
        tip = daily_pass.row_tip(daily.rows[0], daily)
        self.assertIn("지난 바퀴를 잰 기간(12/21 22:00 ~", tip)
        self.assertNotIn("실제로 든 시간 (", tip)

    def test_the_old_time_left_is_not_believed(self):
        """'26초 남음' 에서 진행률 0% 가 나오면 안 된다 - 폴더 수로."""

        with scan_store.session(self.data_dir) as conn:
            self.store(conn, 2, [(path, (START + timedelta(days=2, seconds=index)).isoformat())
                                 for index, (path, _at) in enumerate(self.rows[:111])])
            self.store(conn, 2, [(path, None) for path, _at in self.rows[111:]], "pending")
        snapshot = self.read_old_file()
        self.assertIsNone(run_history.time_share(snapshot.accounts))
        item, = scan_overview.build(snapshot, self.config, now=datetime(2026, 12, 24, 11, 0)).accounts
        self.assertAlmostEqual(item.fraction, 111 / 221)
        self.assertAlmostEqual(item.work_seconds, item.full_seconds * 110 / 221)

    def test_only_scan_hours_of_a_long_period_count(self):
        settings = self.config.settings
        spanned = scan_overview._spanned_seconds
        self.assertEqual(spanned(datetime(2026, 12, 21, 22, 30), datetime(2026, 12, 22, 5, 0), settings), 6.5 * HOUR)
        self.assertEqual(spanned(datetime(2026, 12, 21, 23, 0), datetime(2026, 12, 23, 3, 0), settings), (7 + 5) * HOUR)
        self.assertEqual(spanned(datetime(2026, 12, 18, 22, 0), datetime(2026, 12, 19, 20, 0), settings), 22 * HOUR,
                         "주말은 낮에도 이어 돈다")


class SharedShareTests(unittest.TestCase):
    """진행률은 시간으로 - 하는 중인 계정들의 합. 얼마나 걸릴지 모르는 계정이 끼면 폴더 수로."""

    HALF = dict(baseline_done=90, baseline_total=100, spent_seconds=1800.0, eta_seconds=5400.0, pass_seconds=7000.0)
    REST = dict(baseline_done=0, baseline_total=0, spent_seconds=0.0, eta_seconds=None, pass_seconds=9000.0)
    NEVER = dict(baseline_done=10, baseline_total=100, spent_seconds=0.0, eta_seconds=None, pass_seconds=None)

    def entry(self, account_id, values):
        return SimpleNamespace(account_id=account_id, failed_count=0, partial_paths=[], partial_details=[],
                               pending_baseline_count=0, **values)

    def test_accounts_not_in_a_pass_do_not_count(self):
        entries = [self.entry("a", self.HALF), self.entry("b", self.REST)]
        self.assertEqual(run_history.time_parts(entries), [(1800.0, 7200.0), (0.0, 0.0)])
        self.assertAlmostEqual(run_history.time_share(entries), 0.25)
        self.assertIsNone(run_history.time_share(entries[1:]), "하는 중인 계정이 없다")

    def test_an_account_nobody_can_time_makes_it_unknown(self):
        entries = [self.entry("a", self.HALF), self.entry("n", self.NEVER)]
        self.assertIsNone(run_history.time_parts(entries))
        self.assertIsNone(run_history.time_share(entries))

    def test_the_accounts_page_band_goes_by_time_or_by_folders(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui.accounts_page import AccountsPage

        page = AccountsPage()
        self.addCleanup(page.deleteLater)
        names = {"a": "A", "b": "B"}
        by_time = round_of(("a", "doing", 90, 100, 0.25, 7200.0), ("b", "done", 5, 5, None, 800.0))
        by_folders = round_of(("a", "doing", 90, 100), ("b", "doing", 10, 100))
        for overview, percent, sizes in ((by_time, "32%", [1800, 800]), (by_folders, "50%", [90, 10])):
            page._show_band(overview, names, {"a": "home", "b": "scan"}, {})
            self.assertEqual(page.band.value.text(), percent)
            self.assertEqual([part[0] for part in page.share.parts()], sizes)
            self.assertEqual(page.band.value.text(), f"{overview.percent}%", "홈 · 현황과 같은 숫자")


class SummaryTests(_Scanned):
    """요약은 바퀴를 끝낼 때 한 번 남긴다 - 옛 판이 남긴 것에는 시간이 없다."""

    def old_summary(self):
        """판 .24.2 가 남긴 꼴로 - 형식 10, 새 칸 없음, 폴더당 시간은 중앙값."""

        scan_status.save_summaries(self.data_dir, self.config)
        settings = self.config.settings
        with scan_store.session(self.data_dir) as conn:
            body = json.loads(conn.execute("SELECT payload FROM scan_summaries").fetchone()[0])
            for key in ("pass_seconds", "pass_rough", "pass_stretches", "current_files"):
                del body[key]
            body["seconds_per_dir"] = 0.3
            conn.execute("UPDATE scan_summaries SET payload = ?, input_key = ?", (json.dumps(body), scan_status._summary_key(
                self.account_id, 1, settings.detail_scan_top_n, settings.growth_list_max_depth, 10)))
            conn.commit()

    def test_an_old_summary_is_read_and_only_the_time_is_counted(self):
        self.old_summary()
        with patch.object(scan_status, "_settled_parts", side_effect=AssertionError("다시 만들지 않는다")):
            entry, = self.snapshot().accounts
        self.assertAlmostEqual(entry.pass_seconds, sum(SKEWED), delta=400)

    def test_prepare_fills_the_old_summary_instead_of_rebuilding_it(self):
        self.old_summary()
        self.assertEqual(scan_status.outdated_summaries(self.data_dir, self.config), 1)
        with patch.object(scan_status, "_settled_parts", side_effect=AssertionError("다시 만들지 않는다")):
            self.assertEqual(scan_status.save_summaries(self.data_dir, self.config), 1)
        self.assertEqual(scan_status.outdated_summaries(self.data_dir, self.config), 0)
        with patch.object(pass_time, "measure", side_effect=AssertionError("요약에 있다")):
            entry, = self.snapshot().accounts
        self.assertAlmostEqual(entry.pass_seconds, sum(SKEWED), delta=400)

    def test_a_running_scan_does_not_recount_finished_accounts_every_half_minute(self):
        """그 밤에 끝낸 계정은 실행이 끝나야 요약이 남는다 - 그동안 30초마다 다시 세지 않는다."""

        keeper = nightly_scan._ViewKeeper(self.data_dir, self.config)
        with patch.object(scan_status, "_settled_parts", wraps=scan_status._settled_parts) as settled:
            for _ in range(3):
                nightly_scan._write_scan_view(self.data_dir, self.config, keeper._cache)
        self.assertEqual(settled.call_count, 1)


class JoinedTests(unittest.TestCase):
    """앞 밤들에 거의 다 재고 마지막 몇 폴더만 이 밤에 끝낸 계정 - '끝냄 · 1분' 이었다."""

    def setUp(self):
        i18n.set_language("ko")

    def story(self, run_id, day, spans):
        opens = datetime(2026, 12, day, 22, 0)
        blocks = [night_story.Block(name, name, "project", reason, False, 0, 0, "v", "", opens,
                                    opens + timedelta(minutes=minutes), outcome=outcome)
                  for name, reason, minutes, outcome in spans]
        return night_story.Story(run_id, "night", "paused", opens, opens + timedelta(hours=8), blocks=blocks,
                                 triggered_by="cron")

    def test_the_whole_pass_is_told(self):
        carry, done = night_story.OUT_CARRY, night_story.OUT_DONE
        stories = [self.story("n3", 23, [("a", "resume", 1, done), ("b", "age", 90, done), ("c", "resume", 30, done)]),
                   self.story("n2", 22, [("a", "resume", 480, carry)]),
                   self.story("n1", 21, [("a", "age", 380, carry)])]
        night_story.join_passes(stories)
        why = {block.account_id: block.why for block in stories[0].blocks}
        self.assertEqual(why["a"], (night_story.WHY_JOINED, {"parts": "3", "total": "14시간 21분"}))
        self.assertEqual(why["b"], ("", {}), "한 번에 끝낸 계정은 걸린 시간이 그대로 한 바퀴")
        self.assertEqual(why["c"][0], night_story.WHY_JOINED_LEAST, "앞부분은 여드레 전이라 여기 없다")
        row = run_history.Row("a", "a", False, done, [(datetime(2026, 12, 23, 22), datetime(2026, 12, 23, 22, 1))],
                              60.0, 3, 0, why=why["a"])
        self.assertEqual(run_history.row_why(row)[0],
                         "앞에서 재던 것을 이어 끝냈습니다 - 이 바퀴는 3번에 나눠 모두 14시간 21분 걸렸습니다.")

    def test_last_night_says_the_same(self):
        done = night_story.OUT_DONE
        history = [self.story("n2", 23, [("a", "resume", 1, done)]), self.story("n1", 22, [("a", "age", 60, "carry")])]
        night_story.join_passes(history)
        night = self.story("n2", 23, [("a", "resume", 1, done)])
        night_story.share_passes(night, history)
        self.assertEqual(night.blocks[0].why, (night_story.WHY_JOINED, {"parts": "2", "total": "1시간 1분"}))
        night_story.share_passes(None, history)      # 지난밤이 없어도 선다

    def test_history_joins_what_is_in_the_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir, now = Path(tmp), datetime.now(timezone.utc)
            with scan_store.session(data_dir) as conn:
                for run_id, days, status, minutes in (("one", 2, journal.INTERRUPTED, 300), ("two", 1, journal.DONE, 2)):
                    began = now - timedelta(days=days)
                    scan_store.start_run(conn, run_id, "cron")
                    scan_store.record_parallelism(conn, run_id, 7, False, mode="night")
                    conn.execute("UPDATE scan_runs SET started_at = ?, ended_at = ?, status = 'paused' WHERE run_id = ?",
                                 (began.isoformat(), (began + timedelta(hours=8)).isoformat(), run_id))
                    journal.plan(conn, run_id, [journal.PlanRow("a", "a", 0, 0, 0, "v", journal.SHARE_PROJECT,
                                                                "age" if run_id == "one" else "resume", False)])
                    conn.execute("UPDATE scan_run_accounts SET status = ?, started_at = ?, ended_at = ? WHERE run_id = ?",
                                 (status, began.isoformat(), (began + timedelta(minutes=minutes)).isoformat(), run_id))
                conn.commit()
            for _ in range(2):      # 기억해 둔 이야기를 다시 읽어도 같다
                newest = night_story.history(data_dir)[0]
                self.assertEqual(newest.blocks[0].why[1]["total"], "5시간 2분")


class CountTextTests(unittest.TestCase):
    def test_counts_are_read_at_a_glance(self):
        self.addCleanup(i18n.set_language, "ko")
        i18n.set_language("ko")
        self.assertEqual([formatting.format_count(value) for value in (None, 0, 8200, 31_000, 18_300_000, 120_000_000)],
                         ["-", "0", "8,200", "3.1만", "1,830만", "1.2억"])
        i18n.set_language("en")
        self.assertEqual([formatting.format_count(value) for value in (820, 31_000, 18_300_000)], ["820", "31k", "18M"])


if __name__ == "__main__":
    unittest.main()
