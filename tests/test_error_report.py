"""오류 리포트 (`error_report`) · 스캔이 잠긴 DB 를 기다림 (2026-12-23 실기 E-8M06C-TD5V3-OE · E-8M06C-9WJDM-OE)."""

from __future__ import annotations

import logging
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import (detail_scan, error_report, feedback, i18n, nightly_scan, scan_lock, scan_order, scan_store,
                   sqlite_db)

from tests.test_gui_smoke import HAVE_QT, _GuiCase



def busy():
    return sqlite3.OperationalError("database is locked")


class _Data(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name)

    def night(self, notes):
        now = scan_store.utc_now_iso()
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "r1", "cron")
            scan_store.run_accounts.plan(conn, "r1", [
                self.row(name, index) for index, name in enumerate(notes)])
            for name, note in notes.items():
                scan_store.run_accounts.ended(conn, "r1", name, "error", 1, now, note=note)

    def row(self, name, index):
        import inspect

        fields = inspect.signature(scan_store.run_accounts.PlanRow).parameters
        values = {"account_id": name, "account_name": name, "position": index, "phase": 0, "lane": 0,
                  "volume": "v", "share": "project", "reason": "age", "deferred": False}
        return scan_store.run_accounts.PlanRow(**{key: values[key] for key in fields if key in values})


class ScanWaitsForALockedDbTests(_Data):
    def lock(self):
        with scan_store.session(self.data_dir):
            pass
        other = sqlite3.connect(str(scan_store.db_path(self.data_dir)), isolation_level=None)
        self.addCleanup(other.close)
        other.execute("PRAGMA journal_mode=DELETE")
        other.execute("BEGIN EXCLUSIVE")
        return other

    def test_opening_and_reading_wait_until_it_is_free(self):
        for reading in (False, True):
            with self.subTest(reading=reading):
                other = self.lock()
                with patch.object(sqlite_db, "CONNECT_TIMEOUT_SECONDS", 0), \
                        patch.object(sqlite_db, "_sleep", lambda _s: other.execute("ROLLBACK")):
                    if reading:
                        other.execute("ROLLBACK")
                    with scan_store.patient_session(self.data_dir) as conn:
                        if reading:
                            other.execute("BEGIN EXCLUSIVE")
                        self.assertIsNone(conn.execute("SELECT 1 FROM account_scan_state").fetchone())

    def test_the_window_does_not_wait(self):
        self.lock()
        with patch.object(sqlite_db, "CONNECT_TIMEOUT_SECONDS", 0), \
                patch.object(sqlite_db, "_sleep") as slept, self.assertRaises(sqlite3.OperationalError):
            with scan_store.session(self.data_dir) as conn:
                conn.execute("SELECT 1 FROM account_scan_state").fetchone()
        slept.assert_not_called()

    def account(self, results):
        calls = []

        def baseline(*_args):
            calls.append(1)
            result = results[min(len(calls), len(results)) - 1]
            if isinstance(result, Exception):
                raise result
            return result

        self.addCleanup(detail_scan.take_clock, "a1")
        account = config_module.Account(name="a", path="/acct", account_id="a1")
        with scan_store.session(self.data_dir) as conn, \
                patch.object(nightly_scan, "_process_baseline", baseline), \
                patch.object(nightly_scan, "_sleep"):
            outcome = nightly_scan._process_account_safely(
                conn, self.data_dir, account, config_module.Settings(), datetime.now,
                lambda: False, lambda: False, lambda _p: [], None, None)
        return outcome, len(calls)

    def test_an_account_stopped_by_a_lock_carries_on(self):
        outcome, calls = self.account([busy(), ("done", 1)])
        self.assertEqual((outcome.baseline_status, calls), ("done", 2))

    def test_it_gives_up_in_the_end_and_other_errors_at_once(self):
        outcome, calls = self.account([busy()])
        self.assertEqual((outcome.baseline_status, calls),
                         (nightly_scan.DRAIN_FAILED, len(nightly_scan.ACCOUNT_RETRY_WAITS) + 1))
        self.assertEqual(self.account([ValueError("x")])[1], 1)

    def test_nothing_after_completion_makes_the_account_an_error(self):
        account = config_module.Account(name="a", path="/acct", account_id="a1")
        with scan_store.session(self.data_dir) as conn, \
                patch.object(nightly_scan, "record_scan_usage", side_effect=busy()):
            nightly_scan.finish_generation(conn, self.data_dir, account, 1, config_module.Settings(), datetime.now())
            self.assertEqual(scan_store.get_account_state(conn, "a1").last_completed_generation, 1)


class OldestHalfDoneFirstTests(unittest.TestCase):
    def test_half_done_accounts_go_oldest_first(self):
        now = datetime(2026, 12, 23, 22)
        made = [scan_order.Candidate(name, index, in_progress=True, last_completed_at=last) for index, (name, last)
                in enumerate((("yesterday", now - timedelta(days=1)), ("eight", now - timedelta(days=8)),
                              ("never", None)))]
        self.assertEqual([c.account_id for c, _ in scan_order.order(made, now, 14)], ["never", "eight", "yesterday"])


class ReportTests(_Data):
    def break_it(self):
        with scan_store.session(self.data_dir) as conn:
            with patch.object(sqlite_db.TimedConnection, "_take_write_lock", side_effect=busy()):
                scan_store.get_account_state(conn, "a1")

    def note(self):
        try:
            self.break_it()
        except sqlite3.OperationalError as exc:
            return nightly_scan._note(scan_store.run_accounts.NOTE_ERROR, exc, "/acct/x y")

    def test_a_scan_error_names_the_file_line_function_and_accounts(self):
        note = self.note()
        self.night({"proj_a": note, "proj_b": note})
        (item,) = error_report.scan_items(self.data_dir)
        self.assertEqual((item.kind, item.count, sorted(item.accounts)), (error_report.BUSY, 2, ["proj_a", "proj_b"]))
        self.assertTrue(item.exact)
        self.assertIn(("smvwp/scan_store/checkpoints.py", "get_account_state"),
                      [(rel, name) for rel, _line, name in item.places])
        self.assertEqual(item.message, "/acct/x y")
        self.assertEqual(item.error, "OperationalError: database is locked")
        text = error_report.report_text([item])
        for part in ("smvwp/scan_store/checkpoints.py:", "get_account_state()", "proj_a", item.what(), item.code):
            self.assertIn(part, text)

    def test_an_old_record_without_a_place_is_marked_as_a_guess(self):
        self.night({"p": "error|E-8M06C-TD5V3-OE OperationalError: database is locked"})
        (item,) = error_report.scan_items(self.data_dir)
        self.assertEqual((item.kind, item.exact, item.code), (error_report.BUSY, False, "E-8M06C-TD5V3-OE"))

    def test_normal_reasons_are_not_errors(self):
        self.night({"b": scan_store.run_accounts.NOTE_BACKUP_DAY})
        self.assertEqual(error_report.scan_items(self.data_dir), [])

    def test_no_database_yet_makes_none(self):
        self.assertEqual(error_report.scan_items(self.data_dir), [])
        self.assertFalse(scan_store.db_path(self.data_dir).exists())

    def test_kinds(self):
        cases = {("OperationalError", "disk I/O error"): "disk_io", ("PermissionError", "[Errno 13]"): "permission",
                 ("OSError", "[Errno 28] No space left on device"): "disk_full", ("KeyError", "'x'"): "unknown",
                 ("DatabaseError", "database disk image is malformed"): "corrupt"}
        for (kind, text), wanted in cases.items():
            self.assertEqual(error_report.kind_of(kind, text), wanted, text)
        for kind in error_report.KINDS:
            for part in ("title", "what", "todo"):
                key = f"report_issue.why.{kind}.{part}"
                self.assertNotEqual(i18n.t(key), key)

    def test_the_check_finds_a_lock_and_changes_nothing(self):
        with scan_store.session(self.data_dir):
            pass
        self.assertTrue(all(check.ok for check in error_report.run_checks(self.data_dir, timeout=0)))
        other = sqlite3.connect(str(scan_store.db_path(self.data_dir)), isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        bad = [check for check in error_report.run_checks(self.data_dir, timeout=0) if not check.ok]
        self.assertEqual([check.kind for check in bad], [error_report.BUSY])
        self.assertFalse([p for p in self.data_dir.iterdir() if p.name.startswith(".error-check")])

    def test_a_lock_held_while_a_scan_runs_is_not_called_broken(self):
        """2026-12-29 실기 리포트 "NG 스캔 DB 쓰기 잠금" (10:15) - 15분마다 도는 낮 스캔이 쓰던 때였다."""

        with scan_store.session(self.data_dir):
            pass
        run_id = scan_lock.acquire_lock(self.data_dir, "cron")
        self.addCleanup(scan_lock.release_lock, self.data_dir, run_id)
        other = sqlite3.connect(str(scan_store.db_path(self.data_dir)), isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN EXCLUSIVE")
        checks = error_report.run_checks(self.data_dir, timeout=0)
        self.assertIsNone(checks[1].ok)
        self.assertNotIn(False, [check.ok for check in checks])
        self.assertNotIn("NG ", error_report.report_text([], checks))
        self.assertIn(i18n.t("report_issue.check.scanning", seconds="0"), checks[1].text)


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class ReportDialogTests(_GuiCase):
    def test_the_explanation_follows_when_scan_errors_arrive(self):
        from smvwp.gui.report_issue import ReportIssueDialog

        log = feedback.FeedbackLog(None)
        log.emit(logging.makeLogRecord({"msg": "경고", "levelno": logging.WARNING, "levelname": "WARNING",
                                        "pathname": __file__, "lineno": 1}))
        dialog = ReportIssueDialog(log)
        self.addCleanup(dialog.close)
        dialog._on_scan_items([error_report.Item(code="E-1", kind=error_report.BUSY, scan=True,
                                                 last=datetime.now())])
        self.assertEqual(dialog.table.item(0, 0).text(), i18n.t("report_issue.why.busy.title"))
        self.assertIn(i18n.t("report_issue.why.busy.what"), dialog.explain.toPlainText())

    def test_rows_explanations_check_and_copy(self):
        from smvwp.gui.report_issue import ReportIssueDialog
        from smvwp.qt.QtWidgets import QApplication

        log = feedback.FeedbackLog(None)
        logger = logging.getLogger("smvwp.test_error_report")
        logger.addHandler(log)
        self.addCleanup(logger.removeHandler, log)
        try:
            raise PermissionError(13, "Permission denied", "/x")
        except PermissionError:
            logger.exception("읽지 못함")
        dialog = ReportIssueDialog(log, None, data_dir=self.data_dir)
        self.addCleanup(dialog.close)
        dialog.check()
        deadline = time.monotonic() + 10
        while (dialog.loading() or not dialog.checks) and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertIn(i18n.t("report_issue.why.permission.todo"), dialog.explain.toPlainText())
        self.assertIn("tests/test_error_report.py", dialog.explain.toPlainText())
        self.assertNotIn(" R", dialog.line.text(), "돈 밤이 없으면 빠르기도 없다")
        dialog.copy_report()
        copied = QApplication.clipboard().text()
        self.assertIn("Permission denied", copied)
        self.assertIn(i18n.t("report_issue.check.title"), copied)

    def test_last_nights_reading_speed_goes_with_the_line_and_the_detail(self):
        """2026-12-31 - 빠르기의 금(70% · 40%)이 실기에 맞는지 보려고."""

        from smvwp.gui.report_issue import ReportIssueDialog
        from smvwp.qt.QtWidgets import QApplication

        with patch.object(error_report, "speed_lines", return_value=("R7x16-85-34", ["a 22:00 → 23:00 · 파일 5,900만개"])):
            dialog = ReportIssueDialog(None, None, data_dir=self.data_dir)
            self.addCleanup(dialog.close)
            deadline = time.monotonic() + 10
            while not dialog._speed_lines and time.monotonic() < deadline:
                QApplication.processEvents()
                time.sleep(0.01)
        self.assertTrue(dialog.line.text().endswith(" R7x16-85-34"), dialog.line.text())
        self.assertTrue(dialog.line.text().startswith("SM V"))
        detail = dialog.detail_text()
        self.assertIn(i18n.t("report_issue.detail_speed"), detail)
        self.assertIn("a 22:00 → 23:00 · 파일 5,900만개", detail)


if __name__ == "__main__":
    unittest.main()
