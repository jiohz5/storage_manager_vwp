"""요약 탭 '지난밤' (2026-12-16).

사용자: "요약엔 지난밤 뭘 했는지를 더 잘 보여 줬으면" · "왜 밤에 백업 계정만 도는 것 같지 - 밤엔 프로젝트를
주로 돌라고 했던 것 같은데" · "한 계정만 도는 것도 이상함". 예전 요약은 마지막 실행의 시각 · 걸린 시간 ·
끝난 꼴 알약 하나였고, 어느 계정을 어느 몫으로 언제 돌았는지는 cron 로그에만 있었다.

- 실행이 계정마다 차례 · 몫 · 까닭 · 시작 · 끝 · 그사이 잰 폴더를 남긴다 (`scan_store.run_accounts`).
- `night_story` 가 마지막 밤 · 주말 실행을 골라 (낮 실행이 더 새것이어도) 함께 돈 계정을 줄에 놓는다.
- 요약 탭이 그것을 시간 막대 (`overview_widgets.RunTimeline`) 와 알약으로 그린다.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import detail_scan, night_story, nightly_scan, read_speed, scan_order, scan_store
from smvwp.scan_store import run_accounts as journal
from tests.test_nightly_scan import FakeCommandRunner


def _iso(local: datetime) -> str:
    return local.astimezone(timezone.utc).isoformat()


class JournalStoreTests(unittest.TestCase):
    """차례를 깔고, 시작 · 끝을 고치고, 실행과 함께 지운다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.conn = scan_store.connect(self.data_dir)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def row(self, account_id, **kwargs):
        values = dict(account_id=account_id, account_name=account_id, position=0, phase=0, lane=0,
                      volume="nas:/vol1", share=journal.SHARE_PROJECT, reason=scan_order.REASON_AGE,
                      deferred=False)
        values.update(kwargs)
        return journal.PlanRow(**values)

    def test_plan_start_end_counts_the_folders_read_in_between(self):
        run_id = "run-1"
        scan_store.start_run(self.conn, run_id, "cron")
        journal.plan(self.conn, run_id, [self.row("a", position=0), self.row("b", position=1)])
        scan_store.seed_checkpoints(self.conn, "a", "baseline", 1, ["/a/x", "/a/y", "/a/z"])
        since = journal.started(self.conn, run_id, "a", at="2026-12-15T13:00:00+00:00")
        ids = [row["id"] for row in self.conn.execute(
            "SELECT id FROM scan_checkpoints WHERE account_id = 'a' ORDER BY path")]
        scan_store.mark_done(self.conn, ids[0], size_kb=10)
        scan_store.mark_done(self.conn, ids[1], size_kb=10, error_message="일부만 읽음")
        self.conn.commit()
        journal.ended(self.conn, run_id, "a", journal.INTERRUPTED, 1, since)

        rows = {row["account_id"]: row for row in journal.rows(self.conn, run_id)}
        self.assertEqual(rows["a"]["status"], journal.INTERRUPTED)
        self.assertEqual((rows["a"]["done_dirs"], rows["a"]["partial_dirs"], rows["a"]["left_dirs"]), (2, 1, 1))
        self.assertIsNotNone(rows["a"]["ended_at"])
        self.assertEqual(rows["b"]["status"], journal.PLANNED)   # 시작 못 한 것도 남는다

    def test_rows_go_with_their_run_when_runs_are_pruned(self):
        old = "run-old"
        scan_store.start_run(self.conn, old, "cron")
        journal.plan(self.conn, old, [self.row("a")])
        self.conn.execute("UPDATE scan_runs SET started_at = '2020-01-01T00:00:00+00:00' WHERE run_id = ?", (old,))
        new = "run-new"
        scan_store.start_run(self.conn, new, "cron")
        journal.plan(self.conn, new, [self.row("a")])
        self.conn.commit()
        scan_store.prune_runs(self.conn, 30)
        self.assertEqual(journal.rows(self.conn, old), [])
        self.assertEqual(len(journal.rows(self.conn, new)), 1)


class NightRunJournalTests(unittest.TestCase):
    """야간 스캔이 실제로 남긴다 - 프로젝트가 먼저, 백업은 뒤 몫."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.data_dir = root / "data"
        detail_scan.reset_priority_prefix()
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_DU
        self.config.settings.detail_scan_weekend_through = False
        self.config.settings.parallel_accounts = 1
        self.accounts = {}
        for name in ("pd_backup", "project_a"):
            path = root / name
            path.mkdir()
            self.accounts[name] = config_module.add_account(self.config, name, str(path), data_dir=self.data_dir)
        # 백업 계정은 담기는 위치 아래만 잰다 (판 .18.3). 갈래 하나 - 프로젝트 다음에 백업
        self.config.settings.daytime_scan = False
        self.config.settings.nightly_parallel_accounts = 1
        backup = self.accounts["pd_backup"]
        config_module.set_account_kind(self.config, backup.account_id, config_module.ACCOUNT_KIND_BACKUP)
        roots = []
        for name in ("d1", "d2"):
            (root / "pd_backup" / name).mkdir()
            roots.append(str(root / "pd_backup" / name).replace("\\", "/"))
        config_module.set_backup_roots(self.config, backup.account_id, roots)
        config_module.save_config(self.data_dir, self.config)
        self.lister = lambda path: [f"{path}/d1", f"{path}/d2"]

    def tearDown(self):
        self._tmp.cleanup()

    def run_night(self, clock):
        with patch("smvwp.detail_scan.subprocess.run", side_effect=FakeCommandRunner()):
            return nightly_scan.run_nightly_scan(
                self.data_dir, self.config, triggered_by="cron", clock=clock, top_level_lister=self.lister)

    def test_a_night_run_leaves_each_account_with_share_turn_and_times(self):
        tuesday_night = datetime(2026, 12, 15, 23, 0)
        summary = self.run_night(lambda: tuesday_night)
        self.assertTrue(summary.started)
        with scan_store.session(self.data_dir) as conn:
            run = scan_store.latest_run(conn)
            rows = {row["account_name"]: row for row in journal.rows(conn, run["run_id"])}
        self.assertEqual(run["mode"], "night")
        project, backup = rows["project_a"], rows["pd_backup"]
        self.assertEqual((project["share"], project["phase"]), (journal.SHARE_PROJECT, 0))
        self.assertEqual((backup["share"], backup["phase"], backup["deferred"]), (journal.SHARE_BACKUP, 1, 1))
        self.assertLess(project["position"], backup["position"])
        for row in (project, backup):
            self.assertEqual(row["status"], journal.DONE)
            self.assertIsNotNone(row["started_at"])
            self.assertIsNotNone(row["ended_at"])
            self.assertEqual((row["done_dirs"], row["left_dirs"]), (2, 0))
            self.assertEqual(row["reason"], scan_order.REASON_NEVER)

        story = night_story.load(self.data_dir, guard_events=[])
        self.assertEqual(story.mode, "night")
        self.assertEqual(story.counts(), {night_story.OUT_DONE: 2})
        self.assertEqual(story.shares(), {"project": 1, "backup": 1})
        self.assertEqual(story.lanes, 1)     # 한 볼륨 - 하나씩

    def test_backup_not_reached_when_morning_comes_after_the_projects(self):
        times = {"now": datetime(2026, 12, 15, 23, 0)}
        real = nightly_scan._journal_end

        def end_then_morning(conn, run_id, account, status, generation, since):
            real(conn, run_id, account, status, generation, since)
            times["now"] = datetime(2026, 12, 16, 7, 0)

        with patch.object(nightly_scan, "_journal_end", side_effect=end_then_morning):
            self.run_night(lambda: times["now"])
        story = night_story.load(self.data_dir, guard_events=[])
        by_name = {block.name: block for block in story.blocks}
        self.assertEqual(by_name["project_a"].outcome, night_story.OUT_DONE)
        self.assertEqual(by_name["pd_backup"].outcome, night_story.OUT_NOT_REACHED)


class StoryTests(unittest.TestCase):
    """마지막 밤 실행을 고르고, 함께 돈 계정만 따로 줄을 쓴다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.night_start = datetime(2026, 12, 15, 22, 0)

    def tearDown(self):
        self._tmp.cleanup()

    def add_run(self, conn, mode, started, ended, blocks=()):
        run_id = f"run-{mode}-{started:%H}"
        scan_store.start_run(conn, run_id, "cron" if mode != "day" else "daytime")
        conn.execute("UPDATE scan_runs SET started_at = ?, ended_at = ?, status = 'completed', mode = ?, "
                     "parallel_accounts = 2 WHERE run_id = ?", (_iso(started), _iso(ended), mode, run_id))
        rows = []
        for position, (name, share, phase, start, end, status) in enumerate(blocks):
            rows.append(journal.PlanRow(name, name, position, phase, 0, "v", share, scan_order.REASON_AGE,
                                        phase == 1, status))
        journal.plan(conn, run_id, rows)
        for name, _share, _phase, start, end, _status in blocks:
            if start is not None:
                conn.execute("UPDATE scan_run_accounts SET started_at = ?, ended_at = ? WHERE run_id = ? "
                             "AND account_id = ?", (_iso(start), _iso(end) if end else None, run_id, name))
        conn.commit()
        return run_id

    def test_last_night_is_shown_even_when_a_day_run_is_newer(self):
        at = self.night_start
        hour = timedelta(hours=1)
        with scan_store.session(self.data_dir) as conn:
            night = self.add_run(conn, "night", at, at + 8 * hour, [
                ("p1", "project", 0, at, at + 3 * hour, journal.DONE),
                ("p2", "project", 0, at + hour, at + 2 * hour, journal.DONE),
                ("p3", "project", 0, at + 2 * hour, at + 4 * hour, journal.DONE),
                ("old_bak", "backup", 0, at + 4 * hour, at + 6 * hour, journal.INTERRUPTED),
                ("b1", "backup", 1, None, None, journal.PLANNED),
            ])
            self.add_run(conn, "day", at + 10 * hour, at + 12 * hour)
        story = night_story.load(self.data_dir, guard_events=[
            {"run_id": night, "kind": "hold", "_at": datetime.now(timezone.utc)},
            {"run_id": "other", "kind": "hold", "_at": datetime.now(timezone.utc)},
        ])
        self.assertEqual(story.run_id, night)
        # p1 이 22~01, p2 가 23~24 와 겹침 - 둘. p3 (24~02) 는 p2 가 비운 줄로
        self.assertEqual(story.lanes, 2)
        self.assertEqual([block.name for block in story.pulled_backups], ["old_bak"])
        self.assertEqual(story.counts()[night_story.OUT_NOT_REACHED], 1)
        self.assertEqual(len(story.holds), 1)

    def test_a_run_from_before_the_journal_says_it_has_no_blocks(self):
        with scan_store.session(self.data_dir) as conn:
            self.add_run(conn, "night", self.night_start, self.night_start + timedelta(hours=8))
        story = night_story.load(self.data_dir, guard_events=[])
        self.assertFalse(story.journaled)

    def test_cut_when_the_run_ended_without_an_end_record(self):
        at = self.night_start
        with scan_store.session(self.data_dir) as conn:
            self.add_run(conn, "weekend", at, at + timedelta(hours=8), [
                ("p1", "project", 0, at, None, journal.RUNNING)])
            conn.execute("UPDATE scan_run_accounts SET status = 'running'")
            conn.commit()
        story = night_story.load(self.data_dir, guard_events=[])
        self.assertEqual(story.mode, "weekend")
        self.assertEqual(story.blocks[0].outcome, night_story.OUT_CUT)


class SummaryNightTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app

        _app()
        from smvwp import i18n
        from smvwp.gui.summary_page import SummaryPage

        i18n.set_language("ko")
        self.page = SummaryPage()
        self.page.resize(1200, 700)

    def story(self, journaled=True):
        at = datetime(2026, 12, 15, 22, 0)
        hour = timedelta(hours=1)
        story = night_story.Story(run_id="r", mode="night", status="completed", started=at, ended=at + 8 * hour,
                                  parallel=2, now=at + 9 * hour)
        if journaled:
            story.blocks = [
                night_story.Block("p1", "proj_a", "project", "age", False, 0, 0, "v", journal.DONE,
                                  at, at + 3 * hour, 10, 1, 0, 0, night_story.OUT_DONE),
                night_story.Block("b1", "pd_backup", "backup", "age", True, 1, 0, "v", journal.INTERRUPTED,
                                  at + 3 * hour, at + 8 * hour, 5, 0, 0, 7, night_story.OUT_CARRY),
                night_story.Block("b2", "cae_bak", "backup", "age", True, 1, 0, "v", journal.PLANNED,
                                  outcome=night_story.OUT_NOT_REACHED),
            ]
        story.holds = [at + 4 * hour]
        return story

    def chip_texts(self):
        box = self.page.night_chips
        return [box.itemAt(index).widget().text() for index in range(box.count())
                if box.itemAt(index).widget() is not None]

    def test_the_night_is_drawn_as_a_timeline_with_share_and_outcome_chips(self):
        self.page.show_night(self.story())
        self.assertFalse(self.page.night_box.isHidden())
        self.assertEqual(self.page.night_title.text(), "12/15(화) 밤", "보름 전 것을 '지난밤' 이라 하지 않는다")
        chips = self.chip_texts()
        for text in ("프로젝트 1", "백업 2", "끝냄 1", "이어서 1", "못 미침 1", "함께 최대 1"):
            self.assertIn(text, chips)
        self.assertTrue(any(text.startswith("안전장치 멈춤 1") for text in chips))
        items = self.page.night_line.items()
        self.assertEqual([item[5] for item in items], ["proj_a", "pd_backup"])   # 시작한 것만 칸
        self.assertTrue(items[1][3])                                              # 백업 색
        self.assertEqual(items[0][4], "warn")       # 끝냈지만 못 잰 폴더가 있다
        self.assertEqual(items[1][4], "carry")
        self.assertIn("왜 이 차례", items[0][6])
        self.assertEqual(len(self.page.night_line.holds()), 1)

    def test_the_night_line_draws_its_hour_ticks(self):
        """PySide6 실기 2026-12-17 `[SM E-MTAW8-QH85P-ADMTY-AE]` - 지난밤 시간 막대가 `TimelineBar.ticks` 를
        빌려 쓰는데 그 간격 값(`TICK_STEPS`)이 없어 그릴 때마다 AttributeError, PySide6 는 painter 가 열린
        채 'Cannot destroy paint device that is being painted' 뒤 세그폴트로 꺼졌다."""

        self.page.show_night(self.story())
        line = self.page.night_line
        line.resize(600, line.height())
        labels = [label for _x, label in line.ticks()]
        self.assertEqual(labels[:3], ["22", "00", "02"])
        self.assertFalse(line.grab().isNull())

    def test_the_summary_shows_only_the_chosen_accounts_block(self):
        """2026-12-17 "항상 모든 것은 선택한 계정 내에서" - 요약의 지난밤은 고른 계정의 칸만."""

        self.page.show_night(self.story(), "b1", "pd_backup")
        self.assertEqual([item[5] for item in self.page.night_line.items()], ["pd_backup"])
        chips = self.chip_texts()
        self.assertIn("백업 1", chips)
        self.assertNotIn("프로젝트 1", chips)
        self.page.show_night(self.story(), "zz", "other")
        self.assertFalse(self.page.night_note.isHidden())
        self.assertIn("other 은 이 실행의 차례에 없었습니다", self.page.night_note.text())

    def test_the_chosen_account_says_how_many_files_and_how_fast(self):
        """2026-12-31 사용자 "파일이 몇 개고 분당 몇 개의 파일을 어느 세기로 · 기대되는 속도로 읽었는지". 계정을 고르지
        않은 요약에는 없다 - 계정끼리 더하거나 견주지 않는다 (12-21)."""

        story = self.story()
        story.blocks[0].speed = read_speed.Speed(
            files=60_000_000, folders=6_000_000, measured=60_000_000, seconds=3600.0, level="4x16", level_share=1.0,
            top="7x16", strengths={"3x16": 3600.0}, together=3.0, expected=20_000.0, ratio=0.93)
        told = ["파일 6,000만개", "분당 100만개", "4x16 · 7x16 에서 낮춤", "기대만큼 93%"]
        self.page.show_night(story, "p1", "proj_a")
        chips = self.chip_texts()
        self.assertEqual([text for text in chips if text in told], told)
        self.assertNotIn("함께 최대 1", chips, "계정 하나만 보면 늘 1 이다 - 몇 개가 함께 돌았나는 세기 알약의 툴팁에")
        self.assertIn("파일 6,000만개 · 분당 100만개", self.page.night_line.items()[0][6])
        self.page.show_night(story)
        self.assertFalse([text for text in self.chip_texts() if text in told])
        self.page.show_night(story, "b1", "pd_backup")
        self.assertFalse([text for text in self.chip_texts() if "분당" in text], "모르면 말하지 않는다")

    def test_a_chosen_backup_says_how_many_it_read_again(self):
        """2026-12-31 사용자 "백업 계정은 바뀐 폴더만 잰 건데 분당 파일 … 지나치게 높음"."""

        story = self.story()
        story.blocks[1].speed = read_speed.Speed(
            files=189_000_000, folders=10_500_000, kept=187_360_000, measured=189_000_000, seconds=2220.0, level="7x16",
            level_share=1.0, top="7x16", strengths={"1x16": 2220.0}, together=1.0, note=read_speed.KEPT)
        self.page.show_night(story, "b1", "pd_backup")
        told = ["파일 1.9억개 가운데 164만개 읽음", "분당 폴더 28만개", "7x16 · 혼자", "바뀐 폴더만"]
        self.assertEqual([text for text in self.chip_texts() if text in told], told)
        old = story.blocks[1].speed          # 옛 판의 기록 - 몇 개를 읽었는지 모른다
        old.kept, old.folders, old.rough = None, None, True
        self.page.show_night(story, "b1", "pd_backup")
        chips = self.chip_texts()
        self.assertIn("파일 1.9억개", chips)
        self.assertFalse([text for text in chips if "분당" in text])

    def test_a_run_without_journal_says_it_starts_next_scan(self):
        self.page.show_night(self.story(journaled=False))
        self.assertFalse(self.page.night_note.isHidden())
        self.assertIn("다음 스캔부터", self.page.night_note.text())
        self.assertTrue(self.page.night_scroll.isHidden())

    def test_nothing_yet_hides_the_section(self):
        self.page.show_night(None)
        self.assertTrue(self.page.night_box.isHidden())

    def test_clicking_a_block_opens_that_account_in_the_overview(self):
        """툴팁은 '이 계정의 실행 기록' 이라는데 'run 폴더별' 이 열렸다 - 계정마다 한 일은 현황에 있다."""

        from smvwp.gui.page_parts import TAB_OVERVIEW

        chosen = []
        self.page.finding_chosen.connect(lambda account_id, tab: chosen.append((account_id, tab)))
        self.page.show_night(self.story())
        self.page.night_line.chosen.emit("b1")
        self.assertEqual(chosen, [("b1", TAB_OVERVIEW)])


if __name__ == "__main__":
    unittest.main()
