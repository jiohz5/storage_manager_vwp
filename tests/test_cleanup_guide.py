"""정리 지침 - 상세 스캔이 '무엇이 큰가' 에서 '무엇부터 어떻게' 까지 말한다.

## 왜

표 여럿(용량 변화·큰 파일·큰 폴더·run 폴더·사람별)을 오가며 사람이 짜 맞춰야 했다.
백업 대조 결과는 계정 상세 창 한 탭에만 있어, 백업이 확인된 run/BACKUP(가장 확실한 정리
후보)이 상세 스캔에서는 보이지 않았다.

- 단계는 확실한 것부터: 백업 확인 → 백업 먼저 → 오래 안 바뀐 run → 오래된 큰 폴더 → 큰 파일.
- 앞 단계에 든 것은 뒤 단계에서 빼거나 덜어 같은 용량을 두 번 세지 않는다.
- 확인 명령은 읽기만 (ls·du·find). 지워도 된다고 말하지 않는다.
- 백업 확인은 '따로 브리핑' - 계정별로 묶은 글.
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import cleanup_guide, health, i18n, scan_store
from smvwp import config as config_module

GB = 1024 * 1024
DAY = 86400
NOW = 1_790_000_000.0


def run_health(status, run, backup_kb=100 * GB, run_kb=300 * GB, missing=(), mirror="", auto=False,
               mirror_account_id="b1", match_by=health.MATCH_ITEMS, mirror_kb=None):
    return health.RunHealth(
        account_id="a1", account_name="proj", run_path=run, label=run.rsplit("/", 1)[-1],
        run_size_kb=run_kb, backup_size_kb=backup_kb, mirror_path=mirror,
        mirror_size_kb=mirror_kb if mirror_kb is not None else backup_kb,
        status=status, match_by=match_by, missing_items=list(missing),
        mirror_account_id=mirror_account_id, auto_link=auto)


def entry(runs=(), cold=(), large=(), name="proj", account_id="a1"):
    return SimpleNamespace(
        account_id=account_id, account_name=name, current_scan_at=None,
        runs={"rows": list(runs)}, cold_folders=list(cold), large_files=list(large))


def run_row(path, kb, newest_days_ago, cold=None):
    return {"path": path, "kb": kb, "prev": kb, "note": "compared", "files": 10,
            "newest": NOW - newest_days_ago * DAY, "cold": cold}


# proj 는 proj_backup 에 연결해 둔 계정이다 - '백업 먼저' 는 연결이 있을 때만 (2026-12-18).
ACCOUNTS = [config_module.Account(name="proj", path="/p", account_id="a1", backup_account_id="b1"),
            config_module.Account(name="proj_backup", path="/b", account_id="b1")]


def build(items=(), entries=(), summary=True):
    summary_obj = health.HealthSummary(items=list(items)) if summary else None
    return cleanup_guide.build(summary_obj, SimpleNamespace(accounts=list(entries)), ACCOUNTS,
                               cold_days=180, now=NOW)


class StepTests(unittest.TestCase):
    def setUp(self):
        i18n.set_language("ko")

    def test_the_steps_come_in_order_of_certainty(self):
        self.assertEqual(cleanup_guide.STEPS, (
            cleanup_guide.STEP_BACKED_UP, cleanup_guide.STEP_BACKUP_FIRST,
            cleanup_guide.STEP_IDLE_RUNS, cleanup_guide.STEP_COLD, cleanup_guide.STEP_LARGE))
        guide = build()
        self.assertEqual([step.key for step in guide.steps], list(cleanup_guide.STEPS))
        self.assertTrue(guide.empty)

    def test_a_confirmed_backup_is_a_candidate_with_where_it_was_found(self):
        guide = build([run_health(health.BACKED_UP, "/p/t/01_run_a", mirror="/b/2026/t/gds")])
        step = guide.step(cleanup_guide.STEP_BACKED_UP)
        self.assertEqual(step.count, 1)
        item = step.items[0]
        self.assertEqual(item.path, "/p/t/01_run_a/BACKUP")
        self.assertEqual(item.size_kb, 100 * GB)
        self.assertEqual(item.mirror_account, "proj_backup")
        self.assertFalse(item.auto_link)
        self.assertEqual(guide.reclaimable_kb, 100 * GB)

    def test_missing_and_short_backups_come_second(self):
        guide = build([run_health(health.MISSING, "/p/t/02_run_b", missing=["gds", "lvs"]),
                       run_health(health.PARTIAL, "/p/t/03_run_c", backup_kb=50 * GB)])
        step = guide.step(cleanup_guide.STEP_BACKUP_FIRST)
        self.assertEqual(step.count, 2)
        self.assertEqual(step.total_kb, 150 * GB)
        self.assertEqual(step.items[0].missing, ["gds", "lvs"])
        self.assertEqual(guide.reclaimable_kb, 0)

    def test_a_check_of_the_last_lap_is_told_for_the_account_on_screen_only(self):
        summary = health.HealthSummary(items=[], older=frozenset({"a1"}))
        for account_id, older in (("a1", True), ("b1", False), (None, True)):
            guide = cleanup_guide.build(summary, SimpleNamespace(accounts=[]), ACCOUNTS, now=NOW, account_id=account_id)
            self.assertEqual(guide.health_older, older, account_id)
        self.assertFalse(build(summary=False).health_older)

    def test_backup_first_only_for_accounts_with_a_linked_backup(self):
        """2026-12-18 사용자 "정리 지침의 백업 먼저는 백업 계정이 연동된 경우만 해당". 연결이 없으면 대조가
        백업처럼 보이는 계정에서 저절로 찾는다 - 거기 없다는 것만으로 '백업 먼저' 라고 하지 않는다."""

        unlinked = [config_module.Account(name="proj", path="/p", account_id="a1"),
                    config_module.Account(name="proj_backup", path="/b", account_id="b1")]
        items = [run_health(health.MISSING, "/p/t/02_run_b", missing=["gds"], auto=True),
                 run_health(health.PARTIAL, "/p/t/03_run_c", backup_kb=50 * GB),
                 run_health(health.BACKED_UP, "/p/t/01_run_a", mirror="/b/t/gds", auto=True)]
        guide = cleanup_guide.build(health.HealthSummary(items=items), SimpleNamespace(accounts=[]), unlinked,
                                    cold_days=180, now=NOW)
        self.assertEqual(guide.step(cleanup_guide.STEP_BACKUP_FIRST).count, 0)
        self.assertEqual(guide.step(cleanup_guide.STEP_BACKED_UP).count, 0,
                         "연결이 없으면 '백업 확인' 도 말하지 않는다 (별도의 백업 계정을 쓰는 것이 아니다)")
        self.assertEqual(guide.reclaimable_kb, 0)
        # 연결해 둔 계정이어도 대조가 저절로 찾은 결과(연결 전에 남긴 옛 대조)면 싣지 않는다
        stale = build([run_health(health.MISSING, "/p/t/02_run_b", missing=["gds"], auto=True),
                       run_health(health.BACKED_UP, "/p/t/01_run_a", mirror="/b/t/gds", auto=True)])
        self.assertEqual(stale.step(cleanup_guide.STEP_BACKUP_FIRST).count, 0)
        self.assertEqual(stale.step(cleanup_guide.STEP_BACKED_UP).count, 0)

    def test_runs_before_backup_are_not_listed_in_the_backup_steps(self):
        guide = build([run_health(health.NO_BACKUP_DIR, "/p/t/04_run_d", backup_kb=None),
                       run_health(health.NO_LINK, "/p/t/05_run_e")])
        self.assertEqual(guide.step(cleanup_guide.STEP_BACKED_UP).count, 0)
        self.assertEqual(guide.step(cleanup_guide.STEP_BACKUP_FIRST).count, 0)

    def test_idle_runs_are_those_whose_newest_file_is_old(self):
        guide = build(entries=[entry(runs=[run_row("/p/t/01_run_old", 200 * GB, 400),
                                           run_row("/p/t/02_run_new", 500 * GB, 3)])])
        step = guide.step(cleanup_guide.STEP_IDLE_RUNS)
        self.assertEqual([item.path for item in step.items], ["/p/t/01_run_old"])
        self.assertEqual(step.total_kb, 200 * GB)

    def test_a_confirmed_backup_is_not_counted_again_in_its_idle_run(self):
        """run 은 오래됐고 그 BACKUP 은 확인됨 - run 줄에는 BACKUP 밖의 몫만 남는다."""

        guide = build([run_health(health.BACKED_UP, "/p/t/01_run_old", backup_kb=150 * GB)],
                      [entry(runs=[run_row("/p/t/01_run_old", 200 * GB, 400)])])
        idle = guide.step(cleanup_guide.STEP_IDLE_RUNS)
        self.assertEqual(idle.total_kb, 50 * GB)
        self.assertEqual(guide.step(cleanup_guide.STEP_BACKED_UP).total_kb, 150 * GB)

    def test_a_run_that_is_all_backup_does_not_show_twice(self):
        guide = build([run_health(health.BACKED_UP, "/p/t/01_run_old", backup_kb=200 * GB)],
                      [entry(runs=[run_row("/p/t/01_run_old", 200 * GB, 400)])])
        self.assertEqual(guide.step(cleanup_guide.STEP_IDLE_RUNS).count, 0)

    def test_old_folders_inside_earlier_steps_are_left_out(self):
        cold = [{"path": "/p/t/01_run_old/work", "size_kb": 120 * GB, "cold_kb": 118 * GB,
                 "newest_mtime": NOW - 500 * DAY},
                {"path": "/p/archive", "size_kb": 900 * GB, "cold_kb": 880 * GB,
                 "newest_mtime": NOW - 900 * DAY}]
        guide = build(entries=[entry(runs=[run_row("/p/t/01_run_old", 200 * GB, 400)], cold=cold)])
        self.assertEqual([item.path for item in guide.step(cleanup_guide.STEP_COLD).items],
                         ["/p/archive"])
        self.assertEqual(guide.step(cleanup_guide.STEP_COLD).total_kb, 880 * GB)

    def test_large_files_skip_small_ones_and_those_already_listed(self):
        large = [("/p/archive/dump.tar", 300 * GB, 300 * GB, True),
                 ("/p/sim/out.db", 40 * GB, 10 * GB, True),
                 ("/p/sim/small.log", 2 * GB, 2 * GB, True)]
        cold = [{"path": "/p/archive", "size_kb": 900 * GB, "cold_kb": 880 * GB,
                 "newest_mtime": NOW - 900 * DAY}]
        guide = build(entries=[entry(cold=cold, large=large)])
        self.assertEqual([item.path for item in guide.step(cleanup_guide.STEP_LARGE).items],
                         ["/p/sim/out.db"])

    def test_nothing_is_counted_twice(self):
        guide = build(
            [run_health(health.BACKED_UP, "/p/t/01_run_old", backup_kb=150 * GB)],
            [entry(runs=[run_row("/p/t/01_run_old", 200 * GB, 400)],
                   cold=[{"path": "/p/t/01_run_old", "size_kb": 200 * GB, "cold_kb": 200 * GB,
                          "newest_mtime": NOW - 500 * DAY}],
                   large=[("/p/t/01_run_old/BACKUP/gds/x.gds", 90 * GB, 90 * GB, True)])])
        listed = sum(step.total_kb for step in guide.steps)
        self.assertEqual(listed, 200 * GB)

    def test_without_the_backup_check_the_first_steps_are_unknown_not_empty(self):
        guide = build(entries=[entry(runs=[run_row("/p/t/01_run_old", 200 * GB, 400)])], summary=False)
        self.assertFalse(guide.health_known)
        self.assertEqual(guide.step(cleanup_guide.STEP_IDLE_RUNS).count, 1)

    def test_each_step_keeps_the_biggest_first_and_counts_all(self):
        rows = [run_row(f"/p/t/{index:03d}_run_x", (index + 1) * GB, 400)
                for index in range(cleanup_guide.ITEMS_PER_STEP + 5)]
        step = build(entries=[entry(runs=rows)]).step(cleanup_guide.STEP_IDLE_RUNS)
        self.assertEqual(step.count, cleanup_guide.ITEMS_PER_STEP + 5)
        self.assertEqual(len(step.items), cleanup_guide.ITEMS_PER_STEP)
        self.assertEqual(step.items[0].size_kb, (cleanup_guide.ITEMS_PER_STEP + 5) * GB)
        self.assertEqual(step.total_kb, sum(row["kb"] for row in rows))


class AccountFilterTests(unittest.TestCase):
    """계정 하나만 (2026-12-08 '정리지침도 우측상단에 계정별로 보게').

    정리 지침은 계정 전부를 한 지침으로 냈다. 다른 쪽(용량 변화·큰 파일·큰 폴더·run 폴더)처럼
    화면 머리 오른쪽에서 고른 계정 하나만 본다. 겹침 덜어 내기는 계정 전부로 하므로 계정마다의
    합은 전부의 합과 같다."""

    OTHER = config_module.Account(name="other", path="/q", account_id="c1")

    def setUp(self):
        i18n.set_language("ko")

    def build(self, account_id=None, entries=None):
        items = [run_health(health.BACKED_UP, "/p/t/01_run_a", backup_kb=150 * GB)]
        if entries is None:
            entries = [
                entry(runs=[run_row("/p/t/01_run_a", 200 * GB, 400),
                            run_row("/p/t/02_run_b", 80 * GB, 400)]),
                entry(runs=[run_row("/q/x/01_run_c", 300 * GB, 400)],
                      large=[("/q/big.tar", 40 * GB, 40 * GB, True)], name="other", account_id="c1"),
            ]
        return cleanup_guide.build(health.HealthSummary(items=items), SimpleNamespace(accounts=entries),
                                   ACCOUNTS + [self.OTHER], cold_days=180, now=NOW,
                                   account_id=account_id)

    @staticmethod
    def numbers(guide):
        return {step.key: (step.count, step.total_kb) for step in guide.steps}

    def test_one_account_lists_only_its_own(self):
        guide = self.build("a1")
        self.assertEqual(guide.account_id, "a1")
        self.assertEqual(guide.account_name, "proj")
        self.assertEqual(self.numbers(guide)[cleanup_guide.STEP_BACKED_UP], (1, 150 * GB))
        # 01_run_a 는 BACKUP 밖의 몫 50GB 만 - 계정 하나로 봐도 두 번 세지 않는다.
        self.assertEqual(self.numbers(guide)[cleanup_guide.STEP_IDLE_RUNS], (2, 130 * GB))
        self.assertEqual(self.numbers(guide)[cleanup_guide.STEP_LARGE], (0, 0))
        self.assertEqual({item.account_id for step in guide.steps for item in step.items}, {"a1"})

        other = self.build("c1")
        self.assertEqual(other.account_name, "other")
        self.assertEqual(self.numbers(other)[cleanup_guide.STEP_BACKED_UP], (0, 0))
        self.assertEqual(self.numbers(other)[cleanup_guide.STEP_IDLE_RUNS], (1, 300 * GB))
        self.assertEqual(self.numbers(other)[cleanup_guide.STEP_LARGE], (1, 40 * GB))
        self.assertEqual(other.reclaimable_kb, 0)

    def test_without_an_account_it_is_every_account_as_before(self):
        everyone = self.build()
        self.assertIsNone(everyone.account_id)
        self.assertEqual(everyone.account_name, "")
        for key in cleanup_guide.STEPS:
            with self.subTest(step=key):
                count, total = self.numbers(everyone)[key]
                parts = [self.numbers(self.build(account))[key] for account in ("a1", "b1", "c1")]
                self.assertEqual((count, total), (sum(p[0] for p in parts), sum(p[1] for p in parts)))

    def test_the_cut_comes_after_choosing_the_account(self):
        """한 단계에 싣는 줄은 300 - 계정 전부에서 자른 뒤 고르면 작은 계정의 줄이 사라진다."""

        big = [run_row(f"/q/x/{index:03d}_run_x", (100 + index) * GB, 400)
               for index in range(cleanup_guide.ITEMS_PER_STEP)]
        entries = [entry(runs=[run_row("/p/t/09_run_small", GB, 400)]),
                   entry(runs=big, name="other", account_id="c1")]
        everyone = self.build(entries=entries).step(cleanup_guide.STEP_IDLE_RUNS)
        self.assertNotIn("/p/t/09_run_small", [item.path for item in everyone.items])
        mine = self.build("a1", entries=entries).step(cleanup_guide.STEP_IDLE_RUNS)
        self.assertEqual([item.path for item in mine.items], ["/p/t/09_run_small"])
        self.assertEqual((mine.count, mine.total_kb), (1, GB))


class CommandTests(unittest.TestCase):
    """확인 명령은 읽기만 한다 - 이 프로그램은 어떤 경우에도 파일을 지우지 않는다."""

    READ_ONLY = ("ls ", "du ", "find ")

    def items(self):
        guide = build(
            [run_health(health.BACKED_UP, "/p/t/01_run_a", mirror="/b/2026/t/gds"),
             run_health(health.MISSING, "/p/t/02_run_b", missing=["gds"])],
            [entry(runs=[run_row("/p/t/09_run_z", 200 * GB, 400)],
                   cold=[{"path": "/p/archive", "size_kb": 900 * GB, "cold_kb": 880 * GB,
                          "newest_mtime": NOW - 900 * DAY}],
                   large=[("/p/sim/out.db", 40 * GB, 10 * GB, True)])])
        return [item for step in guide.steps for item in step.items]

    def test_every_command_only_reads(self):
        items = self.items()
        self.assertEqual(len(items), 5)
        for item in items:
            for line in cleanup_guide.commands(item):
                with self.subTest(line=line):
                    self.assertTrue(line.startswith(self.READ_ONLY), line)
                    for word in ("rm ", "mv ", "chmod", ">", "-delete", "-exec"):
                        self.assertNotIn(word, line)

    def test_a_confirmed_backup_puts_both_places_side_by_side(self):
        item = self.items()[0]
        lines = cleanup_guide.commands(item)
        self.assertEqual(lines, ["du -sh '/p/t/01_run_a/BACKUP'/*", "du -sh '/b/2026/t'/*"])

    def test_odd_names_stay_one_word(self):
        self.assertEqual(cleanup_guide.quote("/p/it's here"), "'/p/it'" + "\\" + "''s here'")
        self.assertEqual(cleanup_guide.quote("/p/a b"), "'/p/a b'")


class BriefingTests(unittest.TestCase):
    def setUp(self):
        i18n.set_language("ko")

    def test_the_briefing_groups_by_account_and_says_check_first(self):
        guide = build([run_health(health.BACKED_UP, "/p/t/01_run_a", mirror="/b/2026/t/gds"),
                       run_health(health.BACKED_UP, "/p/t/02_run_b", backup_kb=50 * GB,
                                  mirror="/b/2026/t/lvs")])
        text = cleanup_guide.briefing_text(guide, "261205")
        lines = text.splitlines()
        self.assertIn("2건", lines[0])
        self.assertIn("150", lines[0])
        self.assertIn("261205", text)
        self.assertIn("확인", text)
        self.assertIn("proj", text)
        self.assertIn("/p/t/01_run_a/BACKUP", text)
        self.assertIn("proj_backup: /b/2026/t/gds", text)
        self.assertNotIn("연결 없이", text)
        self.assertNotIn("지워도 됩니다", text)


class SubtreeTests(unittest.TestCase):
    """run 하나 안의 기록된 폴더 - run 폴더 화면이 펼친다."""

    def test_rows_under_a_run_bigger_than_the_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            sizes = {"/p/t": 900 * GB, "/p/t/01_run_a": 800 * GB, "/p/t/01_run_a/work": 700 * GB,
                     "/p/t/01_run_a/work/big": 600 * GB, "/p/t/01_run_a/work/small": 100,
                     "/p/t/01_run_ab": 50 * GB, "/p/t/01_run_a.old": 5 * GB}
            with scan_store.session(data_dir) as conn:
                scan_store.save_tree_entries(conn, "a1", 1, list(sizes.items()), "/p/t")
                rows = scan_store.subtree(conn, "a1", 1, "/p/t/01_run_a", min_kb=GB)
            self.assertEqual([row["path"] for row in rows],
                             ["/p/t/01_run_a/work", "/p/t/01_run_a/work/big"])
            self.assertEqual(rows[1]["size_kb"], 600 * GB)


class _Gui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_gui_smoke import _app

        _app()

    def setUp(self):
        i18n.set_language("ko")
        # 시험 경로(/p/t/...)는 실제로 없다 - 주인 찾기가 뒤에서 '없어짐' 으로 적으면 표가 다시 그려져 그 줄의
        # 백업 칸이 비었다 (PySide6 CI 에서만, 스레드가 먼저 끝날 때). 주인 찾기는 이 시험들의 일이 아니다.
        lookup = patch("smvwp.gui.path_actions.OwnerLookup.request")
        lookup.start()
        self.addCleanup(lookup.stop)


class GuidePageTests(_Gui):
    def page(self):
        from smvwp.gui.guide_page import GuidePage

        page = GuidePage()
        self.addCleanup(page.close)
        return page

    def guide(self):
        return build(
            [run_health(health.BACKED_UP, "/p/t/01_run_a", mirror="/b/2026/t/gds")],
            [entry(runs=[run_row("/p/t/09_run_z", 200 * GB, 400)])])

    def test_the_cards_show_each_step_and_the_band_the_candidates(self):
        from smvwp import formatting

        page = self.page()
        page.show_guide(self.guide())
        card = page.cards[cleanup_guide.STEP_BACKED_UP]
        self.assertEqual((card.count, card.size_kb), (1, 100 * GB))
        self.assertEqual(page.cards[cleanup_guide.STEP_IDLE_RUNS].count, 1)
        self.assertEqual(page.band.value.text(), formatting.format_kb(100 * GB))
        self.assertFalse(any("연결 없이" in text for text in page.band.chip_texts()))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertTrue(page.brief_btn.isVisibleTo(page))

    def test_a_check_of_the_last_lap_wears_a_chip(self):
        """2026-12-29 - 스캔이 도는 동안에는 지난 바퀴의 대조다. '백업 확인' 을 보고 정리하는 사람이 알아야 한다."""

        page, guide = self.page(), self.guide()
        page.show_guide(guide)
        self.assertEqual(page.band.chip_texts(), [])
        guide.health_older = True
        page.show_guide(guide)
        self.assertEqual(page.band.chip_texts(), ["지난 바퀴의 백업 대조"])

    def test_choosing_a_step_lists_its_rows_and_commands(self):
        page = self.page()
        page.show_guide(self.guide())
        page.cards[cleanup_guide.STEP_IDLE_RUNS].click()
        self.assertEqual(page.table.rowCount(), 1)
        self.assertFalse(page.brief_btn.isVisibleTo(page))
        self.assertIn("find '/p/t/09_run_z' -type f -mtime -180", page.commands.toPlainText())

    def test_an_empty_first_step_opens_the_first_step_with_something(self):
        page = self.page()
        page.show_guide(build(entries=[entry(runs=[run_row("/p/t/09_run_z", 200 * GB, 400)])]))
        self.assertTrue(page.cards[cleanup_guide.STEP_IDLE_RUNS].isChecked())

    def test_the_briefing_is_what_the_button_copies(self):
        from smvwp.qt.QtWidgets import QApplication

        page = self.page()
        page.show_guide(self.guide(), scanned_at="261205")
        page.copy_briefing()
        self.assertIn("[백업 확인 - 정리 후보] 1건", QApplication.clipboard().text())
        if page.paths.viewer is not None:
            page.paths.viewer.close()

    def test_before_reading_it_says_so(self):
        page = self.page()
        page.show_guide(None)
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("읽는", page.band.sub.text())


class RunsBackupColumnTests(_Gui):
    """run 폴더 표의 백업 칸 - run/BACKUP 아래가 백업 쪽 계정에 있나."""

    def page(self):
        from smvwp.gui.runs_page import RunsPage

        page = RunsPage()
        self.addCleanup(page.close)
        runs = {"rows": [run_row("/p/t/01_run_a", 300 * GB, 3), run_row("/p/t/02_run_b", 200 * GB, 3),
                         run_row("/p/t/03_run_c", 100 * GB, 3)], "count": 3, "kb": 600 * GB}
        page.show_runs([("proj", "/p", runs, 900 * GB)], "proj")
        return page

    def cells(self, page, column):
        from smvwp.gui import runs_page

        table = page.table
        names = [table.item(row, runs_page.RUN_NAME).text() for row in range(table.rowCount())]
        return dict(zip(names, (table.item(row, column) for row in range(table.rowCount()))))

    def test_each_run_shows_its_backup_state(self):
        from smvwp.gui import runs_page
        from smvwp.gui.widgets import CellDelegate

        page = self.page()
        page.set_health([run_health(health.BACKED_UP, "/p/t/01_run_a", mirror="/b/2026/t/gds"),
                         run_health(health.MISSING, "/p/t/02_run_b", missing=["gds"])])
        cells = self.cells(page, runs_page.RUN_BACKUP)
        # 알약은 백업 계정 쪽 한 마디, 옆 말은 BACKUP 크기 · 백업 쪽 크기 · 덮은 비율 (2026-12-07)
        self.assertEqual(cells["t / 01_run_a"].data(CellDelegate.CHIP_ROLE),
                         ("백업 계정 확인", "tier_normal"))
        self.assertEqual(cells["t / 01_run_a"].text(), "BACKUP 있음 100.0 GB · 백업 쪽 100.0 GB (100%)")
        self.assertIn("/b/2026/t/gds", cells["t / 01_run_a"].toolTip())
        self.assertIn("정리 후보", cells["t / 01_run_a"].toolTip())
        self.assertEqual(cells["t / 02_run_b"].data(CellDelegate.CHIP_ROLE)[0], "백업 계정에 없음")
        self.assertEqual(cells["t / 02_run_b"].text(), "BACKUP 있음 100.0 GB · 백업 쪽에서 못 찾음")
        self.assertIn("gds", cells["t / 02_run_b"].toolTip())
        self.assertEqual(cells["t / 03_run_c"].text(), i18n.t("common.none"))

    def test_partial_coverage_and_no_backup_dir_say_how_much(self):
        from smvwp.gui import runs_page
        from smvwp.gui.widgets import CellDelegate

        page = self.page()
        page.set_health([run_health(health.PARTIAL, "/p/t/01_run_a", mirror="/b/t", mirror_kb=60 * GB),
                         run_health(health.NO_BACKUP_DIR, "/p/t/02_run_b", backup_kb=None),
                         run_health(health.NO_LINK, "/p/t/03_run_c")])
        cells = self.cells(page, runs_page.RUN_BACKUP)
        self.assertEqual(cells["t / 01_run_a"].text(), "BACKUP 있음 100.0 GB · 백업 쪽 60.0 GB (60%)")
        self.assertEqual(cells["t / 02_run_b"].text(), "BACKUP 아직 없음")
        self.assertEqual(cells["t / 02_run_b"].data(CellDelegate.CHIP_ROLE)[0], "BACKUP 아직 없음")
        self.assertEqual(cells["t / 03_run_c"].text(), "백업 계정 연결 없음")

    def test_columns_fit_their_values_and_the_table_gets_most_of_the_height(self):
        """칸마다 제 값이 다 들어가고, 표는 쪽을 다 쓴다 - run 안은 팝업
        (2026-12-07 "리스트는 크게, 세부 트리는 팝업으로"). 폭 나누기 자체는 `test_table_fit` 이 본다."""

        from smvwp.qt.QtWidgets import QApplication

        from smvwp.gui.runs_page import RunsPage

        page = RunsPage()
        self.addCleanup(page.close)
        rows = [run_row(f"/p/t/{index:02d}_run_x", (50 - index) * GB, 3) for index in range(40)]
        page.show_runs([("proj", "/p", {"rows": rows, "count": 40, "kb": 1000 * GB}, 900 * GB)],
                       "proj")
        page.enable_inside(True)
        page.resize(1200, 900)
        page.show()
        for _ in range(3):
            QApplication.instance().processEvents()
        table = page.table
        cells = table.itemDelegate()
        for column in range(table.columnCount()):
            if not table.isColumnHidden(column) and column not in table.column_fit.folded:
                need = cells.natural_width(table.model().index(0, column), table.font())
                with self.subTest(column=column):
                    self.assertGreaterEqual(table.columnWidth(column), need)
        self.assertFalse(page.isAncestorOf(page.inside), "run 안은 표 아래를 나누지 않는다")
        self.assertGreaterEqual(page.table.height(), int(page.height() * 0.7))

    def test_without_the_check_the_column_is_empty(self):
        from smvwp.gui import runs_page

        cells = self.cells(self.page(), runs_page.RUN_BACKUP)
        self.assertEqual({cell.text() for cell in cells.values()}, {i18n.t("common.none")})


class RunInsideTests(_Gui):
    """run 을 고르고 'run 안 보기' 를 누르면 그 안의 큰 폴더가 팝업에 - 가장 가까운 조상 밑에,
    큰 것부터. 열어 둔 채 다른 run 을 고르면 따라 바뀐다."""

    ROWS = [
        {"path": "/p/t/01_run_a/work", "size_kb": 200 * GB, "depth": 4, "file_count": 10,
         "newest_mtime": NOW - 10 * DAY, "cold_kb": 0},
        {"path": "/p/t/01_run_a/work/pnr/big", "size_kb": 150 * GB, "depth": 6, "file_count": 3,
         "newest_mtime": NOW - 400 * DAY, "cold_kb": 150 * GB},
        {"path": "/p/t/01_run_a/sim", "size_kb": 250 * GB, "depth": 4, "file_count": 99,
         "newest_mtime": None, "cold_kb": None},
    ]

    def page(self):
        from smvwp.gui.runs_page import RunsPage

        page = RunsPage()
        self.addCleanup(page.close)
        self.addCleanup(lambda: page.inside_dialog is not None and page.inside_dialog.close())
        return page

    def two_runs(self):
        page = self.page()
        page.enable_inside(True)
        runs = {"rows": [run_row("/p/t/01_run_a", 300 * GB, 3), run_row("/p/t/02_run_b", 200 * GB, 2)],
                "count": 2, "kb": 500 * GB}
        page.show_runs([("proj", "/p", runs, 900 * GB)], "proj")
        asked = []
        page.run_selected.connect(lambda *args: asked.append(args))
        return page, asked

    def row_of(self, page, path):
        return next(row for row in range(page.table.rowCount()) if page.paths.path_at(row) == path)

    def test_the_button_is_only_in_the_detail_scan_tab(self):
        page = self.page()
        self.assertFalse(page.inside_btn.isVisibleTo(page))
        page.enable_inside(True)
        self.assertTrue(page.inside_btn.isVisibleTo(page))
        self.assertFalse(page.inside_btn.isEnabled(), "run 을 고르기 전에는 꺼 둔다")

    def test_rows_hang_under_their_nearest_listed_parent(self):
        panel = self.page().inside
        panel.show_rows("/p/t/01_run_a", "t / 01_run_a", 600 * GB, self.ROWS, GB)
        self.assertEqual(panel.paths(), ["/p/t/01_run_a/sim", "/p/t/01_run_a/work",
                                         "/p/t/01_run_a/work/pnr/big"])
        work = panel.tree.topLevelItem(1)
        self.assertEqual(work.child(0).text(0), "pnr/big")
        self.assertIn("3", panel.title.text())
        self.assertEqual(panel.note.text(), "")

    def test_a_run_recorded_one_level_deep_says_more_comes_next_scan(self):
        panel = self.page().inside
        panel.show_rows("/p/t/01_run_a", "t / 01_run_a", 600 * GB, [self.ROWS[0], self.ROWS[2]], GB)
        self.assertEqual(panel.note.text(), i18n.t("runs.inside.shallow"))

    def test_nothing_recorded_says_so(self):
        panel = self.page().inside
        panel.show_rows("/p/t/01_run_a", "t / 01_run_a", 600 * GB, [], GB)
        self.assertEqual(panel.paths(), [])
        self.assertIn("01_run_a", panel.title.text())

    def test_choosing_a_run_only_readies_the_button(self):
        page, asked = self.two_runs()
        page.table.selectRow(self.row_of(page, "/p/t/01_run_a"))
        self.assertTrue(page.inside_btn.isEnabled())
        self.assertEqual(asked, [], "고르기만 해서는 팝업을 띄우지 않는다")
        self.assertFalse(page.inside_open())
        self.assertFalse(page.isAncestorOf(page.inside))

    def test_the_button_opens_the_popup_and_asks_for_the_inside(self):
        page, asked = self.two_runs()
        page.table.selectRow(self.row_of(page, "/p/t/01_run_a"))
        page.inside_btn.click()
        self.assertTrue(page.inside_open())
        self.assertIs(page.inside_dialog.panel, page.inside)
        self.assertTrue(page.inside_dialog.isAncestorOf(page.inside))
        self.assertEqual(asked, [("/p/t/01_run_a", "t / 01_run_a", 300 * GB)])

    def test_an_open_popup_follows_the_chosen_run(self):
        page, asked = self.two_runs()
        page.table.selectRow(self.row_of(page, "/p/t/01_run_a"))
        page.open_inside()
        page.table.selectRow(self.row_of(page, "/p/t/02_run_b"))
        self.assertEqual([args[0] for args in asked], ["/p/t/01_run_a", "/p/t/02_run_b"])
        dialog = page.inside_dialog
        dialog.close()
        page.table.selectRow(self.row_of(page, "/p/t/01_run_a"))
        self.assertEqual(len(asked), 2, "닫은 뒤에는 따라 바꾸지 않는다")
        page.open_inside()
        self.assertIs(page.inside_dialog, dialog, "한 번 만든 창을 다시 쓴다")
        self.assertEqual(len(asked), 3)

    def test_the_right_click_menu_opens_it_too(self):
        page, asked = self.two_runs()
        row = self.row_of(page, "/p/t/02_run_b")
        [(label, call, shown, _icon)] = page.paths.menu_actions
        self.assertEqual(label(), i18n.t("runs.inside.open"))
        self.assertTrue(shown(row))
        call(row)
        self.assertTrue(page.inside_open())
        self.assertEqual([args[0] for args in asked], ["/p/t/02_run_b"])

    def test_the_popup_fits_a_1080_screen(self):
        page, _asked = self.two_runs()
        page.table.selectRow(0)
        page.open_inside()
        self.assertLessEqual(page.inside_dialog.height(), 1080 * 3 // 4)
        self.assertEqual(page.inside_dialog.windowTitle(), i18n.t("runs.inside.window"))


class OwnerArrivalTests(_Gui):
    """2026-12-07 실기 `[SM W-GTKZQ-MMF5P]` (widgets.py sizeHint 에서 화면 멈춤) - 주인이 하나 올
    때마다 정렬을 껐다 켜서, 표 전체를 다시 줄 세우고 값에 맞추는 칸 폭을 다시 쟀다. run 500줄에
    칸 크기 묻기 349만 번, 43초. 잠깐 모았다가 한 번에 채운다."""

    def page(self, count):
        from unittest.mock import patch

        from smvwp.gui.runs_page import RunsPage

        page = RunsPage()
        self.addCleanup(page.close)
        rows = [run_row(f"/p/t/{index:03d}_run_x", (500 - index) * GB, 3) for index in range(count)]
        with patch("smvwp.gui.path_actions.OwnerLookup.request"):
            page.show_runs([("proj", "/p", {"rows": rows, "count": count, "kb": GB}, GB)], "proj")
        return page, rows

    def owners(self, page):
        from smvwp.gui.runs_page import RUN_OWNER

        return {page.table.item(row, RUN_OWNER).text() for row in range(page.table.rowCount())}

    def test_owners_arriving_one_by_one_are_written_in_one_go(self):
        page, rows = self.page(200)
        toggles = []
        original = page.table.setSortingEnabled
        page.table.setSortingEnabled = lambda on: (toggles.append(on), original(on))[1]
        for row in rows:
            page.paths._fill_owner(row["path"], "kim")
        self.assertEqual(toggles, [], "오는 대로 표를 만지지 않는다")
        page.paths.flush_owners()
        self.assertLessEqual(len(toggles), 2)
        self.assertEqual(self.owners(page), {"kim"})

    def test_they_show_up_shortly_on_their_own(self):
        import time

        from smvwp.qt.QtWidgets import QApplication

        page, rows = self.page(3)
        for row in rows:
            page.paths._fill_owner(row["path"], "lee")
        deadline = time.monotonic() + 3
        while self.owners(page) != {"lee"} and time.monotonic() < deadline:
            QApplication.instance().processEvents()
            time.sleep(0.02)
        self.assertEqual(self.owners(page), {"lee"})


class ScanTabGuideTests(_Gui):
    """상세 스캔 탭 - 정리 지침은 계정별 다음에 고른 계정 하나로, run 폴더는 run 안까지."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        # proj 는 proj_backup 에 연결해 둔 계정 (연결이 없으면 대조하지 않는다 - 2026-12-18)
        self.config.accounts = [
            config_module.Account(name="proj", path="/p", account_id="a1", backup_account_id="b1",
                                  kind=config_module.ACCOUNT_KIND_PROJECT),
            config_module.Account(name="proj_backup", path="/b", account_id="b1",
                                  kind=config_module.ACCOUNT_KIND_BACKUP)]
        sizes = {"/p/t": 900 * GB, "/p/t/01_run_a": 800 * GB, "/p/t/01_run_a/BACKUP": 600 * GB,
                 "/p/t/01_run_a/BACKUP/gds": 600 * GB, "/p/t/01_run_a/work": 150 * GB,
                 "/p/t/01_run_a/work/pnr": 120 * GB}
        mirror = {"/b/2026": 600 * GB, "/b/2026/t": 600 * GB, "/b/2026/t/gds": 600 * GB}
        with scan_store.session(self.data_dir) as conn:
            scan_store.save_tree_entries(conn, "a1", 1, list(sizes.items()), "/p/t")
            scan_store.mark_generation_completed(conn, "a1", 1)
            scan_store.save_tree_entries(conn, "b1", 1, list(mirror.items()), "/b/2026")
            scan_store.mark_generation_completed(conn, "b1", 1)
        from smvwp import nightly_scan
        from smvwp.gui.scan_tab import ScanTab

        nightly_scan.save_summaries(self.data_dir, self.config)
        self.tab = ScanTab(self.data_dir, lambda: self.config)
        self.addCleanup(self.tab.shutdown)
        self.snapshot = nightly_scan.get_status_snapshot(self.data_dir, self.config)

    def ready(self):
        """상태와 백업 대조를 같은 스레드에서 (시험은 스레드를 기다리지 않는다)."""

        from unittest.mock import patch

        def run_now(worker, *args):
            worker._run(*args)
            return True

        with patch("smvwp.gui.scan_tab._HealthWorker.start", run_now):
            self.tab._on_scan_status_ready(self.snapshot)

    def test_the_guide_comes_right_after_the_accounts_page(self):
        """2026-12-08 '계정별 아래로 메뉴 위치 변경' - 예전에는 현황 바로 다음이었다. 계정 하나를
        고르는 쪽들(정리 지침·용량 변화·큰 파일·큰 폴더·run 폴더)이 계정별 아래에 모인다."""

        from smvwp.gui.page_parts import TAB_ACCOUNTS, TAB_GUIDE, TAB_KEYS

        # 최근 늘어난 곳(2026-12-16)은 모든 계정을 가로지르는 요약이라 요약 바로 다음.
        self.assertEqual(TAB_KEYS, [
            "scan.tab.overview", "scan.tab.summary", "scan.tab.recent", "scan.tab.accounts",
            "scan.tab.guide", "scan.tab.growth", "scan.tab.large", "scan.tab.dirs", "scan.tab.runs",
            "scan.tab.history", "scan.tab.owners", "scan.tab.verify", "scan.tab.unread"])
        self.assertEqual(TAB_GUIDE, TAB_ACCOUNTS + 1)
        self.assertEqual(TAB_KEYS[TAB_GUIDE], "scan.tab.guide")
        for index, page in enumerate((
                self.tab.overview_page, self.tab.summary_page, self.tab.recent_page,
                self.tab.accounts_page, self.tab.guide_page, self.tab.growth_page, self.tab.large_page,
                self.tab.dirs_page, self.tab.runs_page, self.tab.history_page, self.tab.owners_page,
                self.tab.verify_page, self.tab.unread_page)):
            self.assertIs(self.tab.detail_stack.widget(index), page, TAB_KEYS[index])
        self.assertTrue(i18n.t("shell.scan.sub.guide"))

    def test_the_guide_follows_the_chosen_account_only(self):
        """2026-12-17 "항상 모든 것은 선택한 계정 내에서 - 계정 상관없이 모두 합친 값은 원하던 바가 아냐" -
        '모든 계정' 단추는 없다."""

        from smvwp.gui.guide_page import COL_ACCOUNT
        from smvwp.gui.page_parts import TAB_GUIDE

        page = self.tab.guide_page
        self.assertFalse(hasattr(page, "all_check"))
        self.tab.retranslate()   # 창이 띄울 때처럼 - 위 콤보를 계정으로 채운다
        combo = self.tab.scan_account_combo
        self.tab.show_page(TAB_GUIDE)
        combo.setCurrentIndex(combo.findData("a1"))
        self.ready()
        card = page.cards[cleanup_guide.STEP_BACKED_UP]
        self.assertEqual((card.count, card.size_kb), (1, 600 * GB))
        self.assertTrue(page.table.isColumnHidden(COL_ACCOUNT), "계정 하나면 계정 칸이 필요 없다")
        self.assertIn("proj", page.band.caption.text())

        # 위 콤보로 백업 쪽 계정을 고르면 그 계정의 지침 - 프로젝트 쪽 BACKUP 은 거기 없다.
        combo.setCurrentIndex(combo.findData("b1"))
        self.assertEqual((card.count, card.size_kb), (0, 0))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("proj_backup", page.band.caption.text())
        self.assertEqual(self.tab._guide_account_id(), "b1")

    def test_the_guide_shows_the_confirmed_backup_of_a_linked_account(self):
        from smvwp.gui.page_parts import TAB_GUIDE

        self.tab.show_page(TAB_GUIDE)
        self.ready()
        self.tab._draw_page(TAB_GUIDE, force=True)
        card = self.tab.guide_page.cards[cleanup_guide.STEP_BACKED_UP]
        self.assertEqual((card.count, card.size_kb), (1, 600 * GB))

    def test_without_a_link_the_guide_says_nothing_about_backup(self):
        """2026-12-18 사용자 "매칭 안 된 계정은 별도의 백업 계정을 쓰는 것이 아니니 관련 표현도 제거" -
        예전에는 연결이 없어도 백업처럼 보이는 계정에서 찾아 '백업 확인' 에 실었다."""

        from smvwp.gui.page_parts import TAB_GUIDE

        self.config.accounts[0].backup_account_id = ""
        self.tab.show_page(TAB_GUIDE)
        self.ready()
        self.tab._draw_page(TAB_GUIDE, force=True)
        for step in (cleanup_guide.STEP_BACKED_UP, cleanup_guide.STEP_BACKUP_FIRST):
            card = self.tab.guide_page.cards[step]
            self.assertEqual((card.count, card.size_kb), (0, 0), step)

    def test_run_folders_start_with_one_account_and_open_inside(self):
        """run 폴더별은 고른 계정 하나 - '모든 계정' 은 없다 (2026-12-17)."""

        from unittest.mock import patch

        page = self.tab.runs_page
        self.assertFalse(hasattr(page, "all_check"))
        self.assertTrue(page.inside_btn.isVisibleTo(page))

        def run_now(worker, *args):
            worker._run(*args)
            return True

        self.ready()
        with patch("smvwp.gui.scan_tab._RunInsideWorker.start", run_now):
            self.tab._on_run_selected("/p/t/01_run_a", "t / 01_run_a", 800 * GB)
        self.assertEqual(page.inside.paths(), ["/p/t/01_run_a/BACKUP", "/p/t/01_run_a/BACKUP/gds",
                                               "/p/t/01_run_a/work", "/p/t/01_run_a/work/pnr"])


if __name__ == "__main__":
    unittest.main()
