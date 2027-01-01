"""export - 스캔 결과를 CSV · JSON 으로 (2027-01-02)."""

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import smvwp_cli
from smvwp import config, export, run_ledger


def entry(name, **parts):
    base = dict(account_name=name, last_completed_generation=2, current_measured_kb=300, previous_measured_kb=100,
                measured_delta_kb=200, current_files=7, current_dirs=3, last_completed_at="2027-01-04T21:00:00+00:00",
                failed_count=0, runs={}, growth=[], large_files=[], large_dirs=[], owners=[], verify=[])
    return SimpleNamespace(**{**base, **parts})


class RowTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = SimpleNamespace(accounts=[
            entry("가", runs={"rows": [
                {"path": "/a/t/01_run_1", "kb": 50, "prev": 20, "note": "", "files": 3, "newest": 1_800_000_000, "cold": 0},
                {"path": "/a/t/02_run_1", "kb": 10, "prev": None, "note": "new", "files": 1, "newest": None, "cold": 0}]},
                large_files=[("/a/=x,y.gds", 40, None, True)]),
            entry("나", owners=[{"name": "kim", "uid": 5, "size_kb": 9, "file_count": 2}]),
            entry("아직", last_completed_generation=None)])

    def test_a_run_row_says_how_it_changed(self):
        columns, rows = export.rows_of("runs", self.snapshot)
        first, second = (dict(zip(columns, row)) for row in rows)
        self.assertEqual((first["account"], first["size_kb"], first["change_kb"], first["state"]), ("가", 50, 30, "compared"))
        self.assertEqual((second["change_kb"], second["state"], second["newest"]), (10, "new", None))

    def test_every_table_has_as_many_cells_as_columns(self):
        full = entry("가", growth=[{"path": "/a", "current_kb": 5, "previous_kb": 2}], large_dirs=[["/a", 5, 2, None, False]],
                     verify=[["/a/drc.log", "DRC", "log", 1, 1_800_000_000]], runs=self.snapshot.accounts[0].runs,
                     large_files=[("/a/x", 1, 1, True)], owners=[{"name": "k", "uid": 1, "size_kb": 1, "file_count": 1}])
        full.ledger = run_ledger.view(run_ledger.merge(run_ledger.empty(), "2027-01-03", [
            run_ledger.Seen("/a/1_run_a", 5, checks={"DRC": ["2027-01-02"]})]))
        for what in export.TABLES:
            with self.subTest(what):
                columns, rows = export.rows_of(what, SimpleNamespace(accounts=[full]))
                self.assertTrue(rows)
                self.assertEqual({len(row) for row in rows}, {len(columns)})

    def test_an_account_that_never_finished_has_no_row(self):
        _columns, rows = export.rows_of("accounts", self.snapshot)
        self.assertEqual([row[0] for row in rows], ["가", "나"])

    def test_only_the_named_account(self):
        _columns, rows = export.rows_of("accounts", self.snapshot, ["나"])
        self.assertEqual([row[0] for row in rows], ["나"])
        with self.assertRaises(export.UnknownAccount):
            export.rows_of("accounts", self.snapshot, ["없음"])

    def test_csv_reads_back_and_json_keeps_unknown_as_null(self):
        columns, rows = export.rows_of("files", self.snapshot)
        back = list(csv.DictReader(io.StringIO(export.text_of(columns, rows, "csv"))))
        self.assertEqual((back[0]["path"], back[0]["previous_kb"], back[0]["compared"]), ("/a/=x,y.gds", "", "1"))
        self.assertIsNone(json.loads(export.text_of(columns, rows, "json"))[0]["previous_kb"])

    def test_a_cell_a_spreadsheet_would_run_is_kept_as_text(self):
        self.assertIn("'=cmd", export.text_of(["owner"], [["=cmd"]], "csv"))


class CommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.data = self.home / "data"
        self.data.mkdir()
        self.addCleanup(config.set_read_only, False)
        config.save_config(self.data, config.AppConfig(settings=config.Settings(), accounts=[]))
        self.snapshot = SimpleNamespace(accounts=[entry("가")])

    def call(self, *more):
        out, err = io.StringIO(), io.StringIO()
        with patch("smvwp.scan_view.load", return_value=self.snapshot), redirect_stdout(out), redirect_stderr(err):
            code = smvwp_cli.main(["export", "accounts", "--data-dir", str(self.data), *more])
        return code, out.getvalue(), err.getvalue()

    def test_to_the_terminal(self):
        code, out, _err = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0].split(",")[:2], ["account", "measured_kb"])

    def test_to_a_file_excel_opens_in_korean(self):
        target = self.home / "a.csv"
        code, out, _err = self.call("--out", str(target))
        self.assertEqual((code, out.count("\n")), (0, 1))
        self.assertTrue(target.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_it_does_not_write_over_a_file(self):
        target = self.home / "a.csv"
        target.write_text("남의 것", encoding="utf-8")
        code, _out, err = self.call("--out", str(target))
        self.assertEqual((code, target.read_text(encoding="utf-8")), (1, "남의 것"))
        self.assertIn("이미", err)

    def test_a_wrong_account_name_says_so(self):
        code, _out, err = self.call("--account", "없음")
        self.assertEqual(code, 1)
        self.assertIn("없음", err)


if __name__ == "__main__":
    unittest.main()
