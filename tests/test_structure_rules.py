"""폴더 이름 규칙을 설정으로 - run 표시 · 단계 폴더 · 백업 단계 (2027-01-02)."""

import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from smvwp import config, health, nightly_scan, scan_store, workflow


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(workflow.use, config.Settings())

    def test_the_default_is_what_it_was(self):
        workflow.use(config.Settings())
        self.assertTrue(workflow.is_run_dir("00_run_0811"))
        self.assertFalse(workflow.is_run_dir("run"))
        self.assertEqual(workflow.stage_names(), ("BACKUP", "CROSSCHECK", "SIGNOFF", "OPUS", "CCOM"))
        self.assertEqual(workflow.backup_dir_for("/a/00_run_1"), "/a/00_run_1/BACKUP")

    def test_another_team_names_its_runs_differently(self):
        workflow.use(config.Settings(run_dir_marks=["_job_", "_run_"], run_stage_dirs=["OUT", "SAVE"], run_backup_dir="SAVE"))
        self.assertTrue(workflow.is_run_dir("a_job_1"))
        self.assertTrue(workflow.is_run_dir("a_run_1"))
        self.assertEqual(workflow.stage_dirs_in(["/r/SAVE", "/r/OUT", "/r/BACKUP"], "/r"), ["OUT", "SAVE"])
        self.assertEqual(workflow.backup_dir_for("/r"), "/r/SAVE")

    def _load(self, **settings):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "config.json").write_text(json.dumps({"settings": settings, "accounts": []}), encoding="utf-8")
            return config.load_config(Path(folder))

    def test_reading_the_settings_puts_the_rules_in_force(self):
        self._load(run_dir_marks=["_job_"])
        self.assertTrue(workflow.is_run_dir("a_job_1"))
        self._load()
        self.assertFalse(workflow.is_run_dir("a_job_1"))

    def test_an_empty_mark_would_make_every_folder_a_run(self):
        for wrong in ([], [""], "_run_", ["a/b"]):
            with self.subTest(wrong), self.assertRaises(config.ConfigError):
                self._load(run_dir_marks=wrong)
        with self.assertRaises(config.ConfigError):
            self._load(run_backup_dir="")


class ScanTests(unittest.TestCase):
    """규칙은 재는 쪽에 닿아야 한다 - 갈래 프로세스와 백업 대조 프로세스는 설정을 새로 읽지 않는다."""

    def setUp(self):
        self.addCleanup(workflow.use, config.Settings())
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = config.Settings(run_dir_marks=["_job_"])

    def test_a_deep_run_is_kept_when_scanned(self):
        deep = self.root / "a" / "1" / "2" / "3" / "4" / "5" / "x_job_7"
        deep.mkdir(parents=True)
        (deep / "f").write_bytes(b"x" * 9000)
        data = self.root / "data"
        data.mkdir()
        nightly_scan.run_nightly_scan(
            data, config.AppConfig(settings=self.settings, accounts=[
                config.Account(name="a", path=str(self.root / "a"), account_id="a")]), bypass_window=True,
            clock=lambda: datetime(2027, 1, 4, 22, 5), baseline_warmup_seconds=0)
        with scan_store.session(data) as conn:
            kept = [row[0] for row in conn.execute("SELECT path FROM baseline_results WHERE path LIKE '%_job_%'")]
        self.assertEqual([os.path.basename(path.replace("\\", "/")) for path in kept], ["x_job_7"])

    def test_the_lane_process_takes_the_rules_with_its_job(self):
        seen = []
        job = nightly_scan._LaneJob(data_dir=str(self.root), account=config.Account(name="a", path=str(self.root)),
                                    settings=self.settings, run_id="r", deadline_at=None, parent_pid=-1)
        with patch.object(nightly_scan, "_child_logging"), \
                patch.object(nightly_scan, "_on_the_side", lambda *_a, **_k: seen.append(workflow.is_run_dir("a_job_1"))):
            nightly_scan._run_lane_job(job)      # 부모가 아니므로 재지 않고 바로 물러난다
        self.assertEqual(set(seen), {True})

    def test_the_backup_compare_process_too(self):
        sender = Mock()
        with patch.object(health, "_check_all", lambda *_a, **_k: workflow.is_run_dir("a_job_1")):
            health._check_all_entry(str(self.root), config.AppConfig(settings=self.settings, accounts=[]), sender, False)
        sender.send.assert_called_once_with(("ok", True))


if __name__ == "__main__":
    unittest.main()
