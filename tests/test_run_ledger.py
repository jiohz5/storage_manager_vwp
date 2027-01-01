"""run 대장과 '과제 이력' 쪽 - 지운 run 도 한 줄은 남는다 (2027-01-02)."""

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from smvwp import config as config_module
from smvwp import i18n, nightly_scan, run_ledger, scan_store, verify_files, workflow
from tests.test_gui_smoke import HAVE_QT, _app

ROOT = "/p/acc"


def seen(name, kb, **more):
    return run_ledger.Seen(f"{ROOT}/{name}", kb, **more)


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.ledger = run_ledger.empty()

    def row(self, name):
        return self.ledger["runs"][f"{ROOT}/{name}"]

    def test_a_deleted_run_keeps_its_line_and_its_last_size(self):
        run_ledger.merge(self.ledger, "2027-01-03", [seen("t/1_run_a", 100)])
        run_ledger.merge(self.ledger, "2027-01-04", [], [f"{ROOT}/t/1_run_a"])
        run_ledger.merge(self.ledger, "2027-01-05", [], [f"{ROOT}/t/1_run_a"])
        self.assertEqual((self.row("t/1_run_a")["gone"], self.row("t/1_run_a")["kb"]), ("2027-01-04", 100))

    def test_a_run_that_came_back_is_there_again(self):
        run_ledger.merge(self.ledger, "2027-01-03", [seen("t/1_run_a", 100)])
        run_ledger.merge(self.ledger, "2027-01-04", [], [f"{ROOT}/t/1_run_a"])
        run_ledger.merge(self.ledger, "2027-01-05", [seen("t/1_run_a", 90)])
        self.assertIsNone(self.row("t/1_run_a")["gone"])

    def test_sizes_are_kept_only_when_they_change_and_the_peak_stays(self):
        for day, kb in (("2027-01-03", 10), ("2027-01-04", 10), ("2027-01-05", 50), ("2027-01-06", 20)):
            run_ledger.merge(self.ledger, day, [seen("t/1_run_a", kb)])
        row = self.row("t/1_run_a")
        self.assertEqual(row["sizes"], [["2027-01-03", 10], ["2027-01-05", 50], ["2027-01-06", 20]])
        self.assertEqual((row["peak"], row["peak_at"], row["last"]), (50, "2027-01-05", "2027-01-06"))

    def test_only_a_run_first_seen_later_has_a_known_start(self):
        run_ledger.merge(self.ledger, "2027-01-03", [seen("t/1_run_a", 1)])
        run_ledger.merge(self.ledger, "2027-01-04", [seen("t/1_run_a", 1), seen("t/2_run_b", 1)])
        self.assertEqual((self.row("t/1_run_a")["known_start"], self.row("t/2_run_b")["known_start"]), (False, True))

    def test_checks_add_up_after_their_logs_are_deleted(self):
        run_ledger.merge(self.ledger, "2027-01-03", [seen("t/1_run_a", 1, checks={"DRC": ["2026-12-30"]})])
        run_ledger.merge(self.ledger, "2027-01-04", [seen("t/1_run_a", 1, checks={"DRC": ["2027-01-04"]})])
        self.assertEqual(self.row("t/1_run_a")["checks"], {"DRC": ["2026-12-30", "2027-01-04"]})
        line = run_ledger.view(self.ledger).lines[0]
        self.assertEqual((line.start, line.last_check), (date(2026, 12, 30), date(2027, 1, 4)))

    def test_it_does_not_grow_without_end(self):
        day = date(2026, 1, 1)
        for index in range(run_ledger.KEEP_POINTS + 30):
            run_ledger.merge(self.ledger, (day + timedelta(days=index)).isoformat(), [seen("t/1_run_a", index + 1)])
        sizes = self.row("t/1_run_a")["sizes"]
        self.assertEqual((len(sizes), sizes[0][1], sizes[-1][1]),
                         (run_ledger.KEEP_POINTS, 1, run_ledger.KEEP_POINTS + 30))


class ScanWorld(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.account = config_module.Account(name="acc", path=ROOT, account_id="acc")

    def generation(self, number, paths, checks=()):
        """끝낸 바퀴 하나 - `paths` 는 `{경로: KB}`."""

        with scan_store.session(self.data) as conn:
            scan_store.save_tree_entries(conn, "acc", number, list(paths.items()), ROOT)
            scan_store.save_verify_files(conn, "acc", number, [
                verify_files.Hit(path, "DRC", verify_files.ROLE_LOG, 1, stamp) for path, stamp in checks])
            nightly_scan.finish_generation(conn, self.data, self.account, number, config_module.Settings(),
                                           datetime(2027, 1, 3 + number, 5, 0))

    def runs(self):
        ledger = run_ledger.load(self.data, "acc")
        return ledger["runs"] if ledger else None


class RecordTests(ScanWorld):
    FIRST = {ROOT: 300, f"{ROOT}/t": 300, f"{ROOT}/t/1_run_a": 200, f"{ROOT}/t/1_run_a/SIGNOFF": 90, f"{ROOT}/t/2_run_b": 100}

    def test_finishing_a_pass_writes_the_ledger(self):
        stamp = datetime(2026, 12, 31, 12).timestamp()
        self.generation(1, self.FIRST, [(f"{ROOT}/t/1_run_a/SIGNOFF/drc.log", stamp)])
        row = self.runs()[f"{ROOT}/t/1_run_a"]
        self.assertEqual((row["kb"], row["first"], row["stages"], row["checks"]),
                         (200, "2027-01-04", ["SIGNOFF"], {"DRC": ["2026-12-31"]}))

    def test_a_run_gone_from_a_folder_that_was_opened_is_marked(self):
        self.generation(1, self.FIRST)
        self.generation(2, {path: kb for path, kb in self.FIRST.items() if "2_run_b" not in path})
        self.assertEqual(self.runs()[f"{ROOT}/t/2_run_b"]["gone"], "2027-01-05")
        self.assertIsNone(self.runs()[f"{ROOT}/t/1_run_a"]["gone"])

    def test_a_run_we_could_not_look_for_is_not_called_deleted(self):
        self.generation(1, self.FIRST)
        self.generation(2, {ROOT: 300, f"{ROOT}/t": 300})       # t 안은 이번에 적히지 않았다
        self.assertIsNone(self.runs()[f"{ROOT}/t/2_run_b"]["gone"])
        self.assertEqual(self.runs()[f"{ROOT}/t/2_run_b"]["last"], "2027-01-04")

    def test_a_backup_account_is_not_recorded(self):
        self.account.kind = config_module.ACCOUNT_KIND_BACKUP
        self.generation(1, self.FIRST)
        self.assertIsNone(self.runs())

    def test_a_broken_ledger_is_put_aside_not_written_over(self):
        place = run_ledger.path_for(self.data, "acc")
        place.parent.mkdir()
        place.write_text("{반쯤", encoding="utf-8")
        with self.assertLogs("smvwp.run_ledger", "WARNING"):
            self.generation(1, self.FIRST)
        aside = list(place.parent.glob("acc.broken-*.json"))
        self.assertEqual([path.read_text(encoding="utf-8") for path in aside], ["{반쯤"])
        self.assertEqual(len(self.runs()), 2)

    def test_a_ledger_that_cannot_be_written_does_not_fail_the_pass(self):
        (self.data / run_ledger.FOLDER).write_text("폴더 자리에 파일", encoding="utf-8")
        with self.assertLogs("smvwp.nightly_scan", "WARNING"):
            self.generation(1, self.FIRST)
        with scan_store.session(self.data) as conn:
            self.assertEqual(scan_store.get_account_state(conn, "acc").last_completed_generation, 1)

    def test_an_update_starts_it_from_the_last_pass(self):
        self.generation(1, self.FIRST)
        run_ledger.path_for(self.data, "acc").unlink()
        config = config_module.AppConfig(settings=config_module.Settings(), accounts=[self.account])
        self.assertEqual(nightly_scan.fill_ledgers(self.data, config), 1)
        self.assertEqual(len(self.runs()), 2)
        self.assertEqual(nightly_scan.fill_ledgers(self.data, config), 0, "있는 대장은 건드리지 않는다")

    def test_the_account_id_cannot_lead_outside(self):
        self.assertEqual(run_ledger.path_for(self.data, "../../x").parent, self.data / run_ledger.FOLDER)


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class PageTests(unittest.TestCase):
    def setUp(self):
        _app()
        i18n.set_language(i18n.KOREAN)
        from smvwp.gui.history_page import HistoryPage

        self.page = HistoryPage()
        self.addCleanup(self.page.deleteLater)
        self.account = SimpleNamespace(account_id="acc", name="acc", path=ROOT)
        ledger = run_ledger.empty()
        run_ledger.merge(ledger, "2027-01-03", [
            seen("t/1_run_a", 4 * 1024 ** 2, checks={"DRC": ["2026-12-24", "2027-01-02"]}), seen("t/2_run_b", 1024 ** 2)])
        run_ledger.merge(ledger, "2027-01-05", [seen("t/1_run_a", 5 * 1024 ** 2), seen("t/3_run_c", 10)], [f"{ROOT}/t/2_run_b"])
        self.view = run_ledger.view(json.loads(json.dumps(ledger)))

    def cells(self, column):
        return [self.page.table.item(row, column).text() for row in range(self.page.table.rowCount())]

    def test_the_deleted_run_is_listed_with_its_largest_size(self):
        from smvwp.gui import history_page as module

        self.page.show_account({"acc": self.view}, self.account)
        runs = self.cells(module.H_RUN)
        at = runs.index("t/2_run_b")
        self.assertEqual(len(runs), 3)
        self.assertEqual((self.cells(module.H_SIZE)[at], self.cells(module.H_PEAK)[at]), (i18n.t("runlog.gone"), "1.0 GB"))
        self.assertIn("1", self.page.band.chip_row.texts()[1])

    def test_the_span_runs_from_the_first_check_to_the_last_day(self):
        from smvwp.gui import history_page as module

        self.page.show_account({"acc": self.view}, self.account)
        at = self.cells(module.H_RUN).index("t/1_run_a")
        start, end, checks, gone = self.page.table.item(at, module.H_SPAN).data(module.SpanDelegate.SPAN_ROLE)
        self.assertEqual((start, end, len(checks), gone), (0.0, 1.0, 2, False))
        self.page.resize(1100, 400)
        self.assertFalse(self.page.grab().isNull())

    def test_another_account_is_not_shown(self):
        self.page.show_account({"acc": self.view}, SimpleNamespace(account_id="other", name="o", path="/o"))
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertTrue(self.page.empty.isVisibleTo(self.page))


class RuleTests(unittest.TestCase):
    def test_stages_follow_the_configured_names(self):
        self.addCleanup(workflow.use, config_module.Settings())
        workflow.use(config_module.Settings(run_stage_dirs=["OUT", "CHECK"]))
        ledger = run_ledger.merge(run_ledger.empty(), "2027-01-03", [seen("1_run_a", 1, stages=["CHECK", "OUT"])])
        self.assertEqual(ledger["runs"][f"{ROOT}/1_run_a"]["stages"], ["OUT", "CHECK"])


if __name__ == "__main__":
    unittest.main()
