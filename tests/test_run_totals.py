"""run 합계가 계정 잰 합계를 넘지 않는다 - 나눠 잰 폴더의 옛 줄.

2026-12-08 실기: 'run 폴더별' 이 스냅샷을 뺀 뒤에도 "계정보다 많이 잡혔다". 단위(1024)는
어디서나 같다 - `du -k` 도 순회도 화면도 KiB 다. 갈린 곳은 **나눠 잰 폴더**였다.

- 큰 폴더는 시간 안에 못 끝내면 끝난 아래 폴더까지만 남기고 (`_save_outcome`), 못 끝난 아래
  폴더는 따로 다시 잰다. 그런데 못 끝난 아래 폴더 **안에서** 이미 끝난 run 의 줄이 먼저 남는다.
- 그 아래 폴더를 다시 잴 때(몇 시간 · 다음 밤) 그 run 이 지워졌거나 이름이 바뀌었으면, 새로 잰
  것은 그것을 모르는데 옛 줄은 그대로였다 - run 합계에는 들고, 계정 합계(다시 잰 폴더)에는 없다.
- 다시 잴 폴더가 그사이 사라졌거나(사라짐) 못 잤으면(오류) 그 아래 옛 run 은 계정 합계 밖에
  남았다.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import detail_scan, i18n, scan_status, scan_store
from smvwp.scan_store import results


def _cut(entries):
    """시간 안에 못 끝낸 잼 - 루트 줄 없이 끝난 것만."""

    return detail_scan.DuTreeOutcome(entries=entries, root_size_kb=None, completed=False,
                                     timed_out=True)


def _done(path, entries):
    size = dict(entries)[path]
    return detail_scan.DuTreeOutcome(entries=entries, root_size_kb=size, completed=True)


class _Walks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.root = Path(tmp.name) / "acct"
        self.root.mkdir()
        self.acct = self.root.as_posix()
        self.config = config_module.load_config(self.data_dir)
        self.config.accounts = [config_module.Account(name="proj", path=self.acct, account_id="a1")]

    def p(self, relative):
        return f"{self.acct}/{relative}"

    def scan(self, tops, outcomes, subdirs):
        """체크포인트를 큐가 빌 때까지 - 잼은 `outcomes`, 쪼갤 때 본 아래 폴더는 `subdirs`."""

        def measure(path, *_args, **_kwargs):
            return outcomes[path]

        def children(path, *_args, **_kwargs):
            return list(subdirs.get(path, []))

        with scan_store.session(self.data_dir) as conn, \
                patch.object(detail_scan, "measure_tree", side_effect=measure), \
                patch.object(detail_scan, "list_immediate_subdirs", side_effect=children):
            scan_store.seed_checkpoints(conn, "a1", scan_store.BASELINE, 1, [self.p(t) for t in tops])
            while True:
                checkpoint = scan_store.next_pending(conn, "a1", scan_store.BASELINE, 1)
                if checkpoint is None:
                    break
                detail_scan.process_one_checkpoint(conn, checkpoint, timeout_seconds=60, generation=1)
            scan_store.mark_generation_completed(conn, "a1", 1)

    def runs(self):
        with scan_store.session(self.data_dir) as conn:
            return scan_store.run_folders(conn, "a1", 1, None, self.acct)

    def total(self):
        with scan_store.session(self.data_dir) as conn:
            return scan_store.measured_total_kb(conn, "a1", 1)

    def rows_named(self, name):
        with scan_store.session(self.data_dir) as conn:
            return conn.execute("SELECT COUNT(*) FROM baseline_results WHERE path LIKE ?",
                                (f"%/{name}",)).fetchone()[0]


class RemeasuredFolderTests(_Walks):
    def test_a_run_gone_before_its_folder_was_measured_again_is_not_counted(self):
        """top 은 시간 안에 못 끝났다 - work 안의 run 둘은 끝났지만 work 는 아니다. work 를 따로
        다시 잴 때 old_run_9 는 지워졌다."""

        top, work = self.p("top"), self.p("top/work")
        self.scan(["top"], {
            top: _cut([(self.p("top/done"), 100), (self.p("top/work/old_run_9"), 300),
                       (self.p("top/work/keep_run_1"), 50)]),
            work: _done(work, [(self.p("top/work/keep_run_1"), 60), (work, 70)]),
        }, {top: [self.p("top/done"), work]})

        found = self.runs()
        self.assertEqual(self.total(), 170)
        self.assertEqual((found["count"], found["kb"]), (1, 60),
                         "다시 잰 work 안에 없는 run 은 세지 않는다")
        self.assertLessEqual(found["kb"], self.total())
        self.assertEqual(self.rows_named("old_run_9"), 0, "다시 잰 폴더 아래 옛 줄은 지운다")

    def test_a_folder_gone_before_it_was_measured_again_leaves_no_runs(self):
        top = self.p("top2")
        self.scan(["top2"], {
            top: _cut([(self.p("top2/a"), 10), (self.p("top2/gone/x_run_1"), 500)]),
            self.p("top2/gone"): detail_scan.DuTreeOutcome(entries=[], error_message="No such file"),
        }, {top: [self.p("top2/a"), self.p("top2/gone")]})

        found = self.runs()
        self.assertEqual(self.total(), 10)
        self.assertEqual((found["count"], found["kb"]), (0, 0))
        self.assertEqual(self.rows_named("x_run_1"), 0, "사라진 폴더 아래 옛 줄은 지운다")

    def test_a_folder_that_could_not_be_measured_keeps_its_runs_out_of_the_total(self):
        """못 잰(오류) 폴더 아래의 run 은 계정 합계 밖이다 - 목록 · 합계에서 빼고 따로 센다."""

        (self.root / "top3" / "bad").mkdir(parents=True)
        top = self.p("top3")
        self.scan(["top3"], {
            top: _cut([(self.p("top3/ok"), 5), (self.p("top3/bad/y_run_1"), 400)]),
            self.p("top3/bad"): detail_scan.DuTreeOutcome(entries=[], error_message="Permission denied"),
        }, {top: [self.p("top3/ok"), self.p("top3/bad")]})

        found = self.runs()
        self.assertEqual(self.total(), 5)
        self.assertEqual((found["count"], found["kb"]), (0, 0))
        self.assertEqual((found["outside"], found["outside_kb"]), (1, 400))

    def test_whole_folders_still_count_every_run(self):
        top = self.p("top4")
        entries = [(self.p("top4/a_run_1"), 30), (self.p("top4/b_run_2"), 20),
                   (self.p("top4/b_run_2/in_run_3"), 10), (top, 60)]
        self.scan(["top4"], {top: _done(top, entries)}, {})
        found = self.runs()
        self.assertEqual((found["count"], found["kb"], found["outside"], found["stale"]), (2, 50, 0, 0))


class OlderRowsTests(_Walks):
    """고치기 전에 남은 줄 - 다음 바퀴를 기다리지 않고 읽을 때 가린다."""

    def save_at(self, when, root, entries):
        with patch.object(results, "utc_now_iso", return_value=when), \
                scan_store.session(self.data_dir) as conn:
            scan_store.save_tree_entries(conn, "a1", 1, entries, root)

    def test_a_run_older_than_the_folder_measured_again_is_left_out(self):
        self.save_at("2026-12-07T13:00:00+00:00", self.p("top"),
                     [(self.p("top/done"), 100), (self.p("top/work/old_run_9"), 300),
                      (self.p("top/work/keep_run_1"), 50)])
        self.save_at("2026-12-07T15:00:00+00:00", self.p("top/work"),
                     [(self.p("top/work/keep_run_1"), 60), (self.p("top/work"), 70)])
        found = self.runs()
        self.assertEqual((found["count"], found["kb"]), (1, 60))
        self.assertEqual((found["stale"], found["stale_kb"]), (1, 300))
        self.assertLessEqual(found["kb"], self.total())


class SummaryFormatTests(_Walks):
    def test_summaries_from_before_are_made_again_but_still_read(self):
        """요약 형식을 올렸다 - 다음 밤 · prepare 가 새로 남기고, 그동안 창은 옛 것을 그대로 읽는다
        (창이 스스로 다시 세면 DB 를 오래 쥔다)."""

        self.assertGreaterEqual(scan_status.SUMMARY_FORMAT, 10)
        self.assertIn(scan_status.SUMMARY_FORMAT - 1, scan_status.SUMMARY_ALSO_READABLE)


class BandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_gui_smoke import _app

        _app()

    def test_runs_left_out_are_shown_as_chips(self):
        from smvwp.gui.scan_pages import RunsPage

        i18n.set_language("ko")
        page = RunsPage()
        self.addCleanup(page.close)
        runs = {"rows": [{"path": "/acct/t/a_run_1", "kb": 60, "prev": None, "note": "unknown",
                          "files": None, "newest": None, "cold": None}],
                "count": 1, "kb": 60, "compared": False, "new": 0, "gone": 0, "change_kb": 0,
                "outside": 2, "outside_kb": 400, "stale": 3, "stale_kb": 300}
        page.show_runs([("proj", "/acct", runs, 170)], "proj")
        band = page.band
        chips = [band.chips.itemAt(i).widget() for i in range(band.chips.count())
                 if band.chips.itemAt(i).widget() is not None]
        texts = [chip.text() for chip in chips]
        self.assertIn(i18n.t("runs.chip.outside", count=2), texts)
        self.assertIn(i18n.t("runs.chip.stale", count=3), texts)


if __name__ == "__main__":
    unittest.main()
