"""서버 부하 이력 창을 실제로 띄워 본다 (화면 없이).

## 여기서 지키는 것

- **아직 안 쌓인 것과 한가한 것을 구분한다.** 빈 표를 그냥 두면 "서버가
  한가하다"로 읽히는데, 사실은 아직 못 잰 것이다.
- 우리 스캔이 섞인 시간대를 표시한다. 안 하면 "새벽은 한가하다"를 그대로
  믿게 되는데 그 한가함 안에 우리가 들어 있다.
- 대기(queue)가 왕복(rtt)보다 큰 마운트를 눈에 띄게 한다 - 그때 병렬을 줄이면
  정확히 반대 처방이다.
"""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from smvwp.qt.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:  # pragma: no cover - PyQt5 없는 환경
    HAVE_QT = False

from smvwp import config as config_module, nfsstat, procstat, scan_store, servermon

_APP = None


def _app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
        from smvwp.gui import theme

        theme.apply(_APP)
    return _APP


def sample(hours_ago=1, busy=40.0, scanning=False, blocked_others=0,
           processes=(), mounts=()):
    stamp = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
    return servermon.ServerSample(
        sampled_at=stamp, interval_seconds=15.0, cpu_count=32,
        cpu_busy_percent=busy, cpu_iowait_percent=2.0, load_avg_1m=busy / 8,
        procs_blocked=blocked_others, blocked_others=blocked_others,
        memory_total_kb=1000, memory_available_kb=600, memory_used_percent=40.0,
        scan_cpu_percent=26.0 if scanning else None,
        scan_process_count=3 if scanning else 0,
        processes=list(processes), mounts=list(mounts),
    )


def process(pid, comm, user, cpu, rss_kb=1000, ours=False):
    return procstat.ProcessLoad(
        pid=pid, comm=comm, cpu_percent=cpu, rss_kb=rss_kb, state="R",
        user=user, is_ours=ours, cmdline=f"/tools/{comm} -run",
    )


def mount(point="/mnt/a", rtt=0.2, queue=0.05, ops=1000):
    item = nfsstat.MountDelta(
        device="filer:/ifs/a", mount_point=point, nfs_version="3",
        seconds=15.0, total_ops=ops, ops_per_second=ops / 15.0,
    )
    item.ops["GETATTR"] = nfsstat.OpDelta(
        name="GETATTR", ops=ops, avg_rtt_ms=rtt, avg_queue_ms=queue
    )
    return item


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
class LoadDialogTests(unittest.TestCase):
    def setUp(self):
        _app()
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data_dir = Path(self.tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self._close)

    def _close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def save(self, item, scanning=False):
        scan_store.save_server_sample(
            self.conn, item,
            source=scan_store.SOURCE_SCAN if scanning else scan_store.SOURCE_COLLECTOR,
            run_id="night-1" if scanning else None,
        )

    def dialog(self, everything=False):
        """`everything` - '다른 작업도 보기' 를 켠다 (기본은 우리 스캔 작업만)."""

        from smvwp.gui import load_dialog

        # 읽기는 작업 스레드로 도는데, 시험에서 스레드를 기다리면 장비가 바쁠 때
        # 들쭉날쭉해진다. 같은 함수를 그 자리에서 부른다.
        #
        # 패치를 **시험이 끝날 때까지** 걸어 둔다. 만드는 동안만 걸면 콤보를
        # 바꿔 다시 읽는 순간 진짜 스레드로 새고, 결과가 시험이 끝난 뒤에 와서
        # 아무 것도 안 바뀐 것처럼 보인다 (실제로 그렇게 헛짚었다).
        def run_here(reader, days, by):
            reader._run(days, by)
            return True

        patcher = patch.object(
            load_dialog._LoadReader, "run_async", autospec=True, side_effect=run_here
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        # 지금 도는 스캔은 시험이 `show_now` 로 직접 넣는다 - 스레드를 띄우지 않는다.
        quiet = patch("smvwp.gui.now_strip.NowReader.start", return_value=True)
        quiet.start()
        self.addCleanup(quiet.stop)
        dialog = load_dialog.LoadDialog(self.data_dir, self.config)
        self.addCleanup(dialog.close)
        self.addCleanup(dialog._now_timer.stop)
        if everything:
            dialog.others_check.setChecked(True)
        return dialog

    def column(self, table, index):
        return [
            table.item(row, index).text() if table.item(row, index) else ""
            for row in range(table.rowCount())
        ]

    # -- 아직 없을 때 ---------------------------------------------------
    def test_no_samples_says_so_rather_than_showing_an_empty_table(self):
        """빈 표는 '서버가 한가하다'로 읽힌다 - 사실은 아직 못 잰 것이다."""

        from smvwp import i18n, loadreport

        dialog = self.dialog()
        self.assertEqual(dialog.empty_reason.kind, loadreport.EMPTY_NOT_COLLECTED)
        self.assertEqual(dialog.summary.text(), i18n.t("load.why.not_collected"))
        self.assertFalse(dialog.why_row.isHidden())
        self.assertEqual(dialog.why_collected.text(), i18n.t("load.why.chip.never"))
        self.assertEqual(dialog.why_samples.text(), i18n.t("load.why.chip.no_samples"))
        self.assertTrue(dialog.why_outcome.isHidden())
        self.assertEqual(dialog.hours_table.rowCount(), 0)

    # -- 비었을 때 왜인가 ------------------------------------------------
    #
    # 실기에서 몇 주째 '아직 부하 표본이 없습니다' 였다. 그 한 문장은 수집기가 안 돈
    # 것인지, 재다 실패한 것인지, 스캔 DB 가 잠겨 건너뛴 것인지, cron 이 옛 판을
    # 부르는 것인지 가르지 못했다 - 화면을 찍어 보내도 까닭을 알 수 없었다.
    def collect(self, take_one=None, save_error=None):
        """수집 한 바퀴를 진짜로 돌린다 (df 와 재는 쪽만 가짜) - `view/cycle.json` 이 남는다."""

        from smvwp import cycle

        if take_one is None:
            take_one = lambda work, with_cmdline, **_kw: (work(), sample(hours_ago=0))[1]  # noqa: E731
        patches = [
            patch.object(cycle.servermon, "take_one", side_effect=take_one),
            patch.object(cycle.collector, "collect_all", return_value=[]),
            patch.object(cycle.reports, "ensure_scheduled"),
            patch.object(cycle.forecast_notify, "build_forecasts", return_value=[]),
            patch.object(cycle.forecast_notify, "notify_forecasts"),
        ]
        if save_error is not None:
            patches.append(patch.object(cycle.scan_store, "save_server_sample",
                                        side_effect=save_error))
        for item in patches:
            item.start()
        try:
            cycle.run_collection_cycle(self.data_dir, self.config)
        finally:
            for item in reversed(patches):
                item.stop()

    def df_sample(self, minutes_ago=3):
        """df 표본 한 줄 - 누군가(cron) 수집은 했다."""

        from smvwp import store

        stamp = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
        with store.session(self.data_dir) as conn:
            store.insert_samples(conn, [store.SampleRecord(account_id="a1", collected_at=stamp, ok=True)])

    def test_a_failed_measurement_is_named_with_its_error(self):
        from smvwp import i18n, loadreport

        def explode(work, with_cmdline, **_kw):
            raise OSError("mountstats 를 못 읽음")

        with self.assertLogs("smvwp.cycle", "ERROR"):
            self.collect(explode)
        dialog = self.dialog()
        self.assertEqual(dialog.empty_reason.kind, loadreport.OUTCOME_MEASURE_FAILED)
        self.assertEqual(dialog.why_outcome.text(), i18n.t("load.why.outcome.measure_failed"))
        self.assertEqual(dialog.why_outcome.kind, "tier_alert")
        self.assertIn("mountstats 를 못 읽음", dialog.why_outcome.toolTip())
        self.assertNotEqual(dialog.why_collected.text(), i18n.t("load.why.chip.never"))

    def test_a_locked_scan_database_is_named(self):
        import sqlite3

        from smvwp import loadreport

        with self.assertLogs("smvwp.cycle", "WARNING"):
            self.collect(save_error=sqlite3.OperationalError("database is locked"))
        dialog = self.dialog()
        self.assertEqual(dialog.empty_reason.kind, loadreport.OUTCOME_LOCKED)
        self.assertEqual(dialog.why_outcome.kind, "tier_warn")
        self.assertIn("1", dialog.why_outcome.text())        # '스캔 DB 잠김 · 1벌 대기'

    def test_a_machine_without_proc_is_named(self):
        from smvwp import loadreport

        with self.assertLogs("smvwp.cycle", "WARNING"):
            self.collect(lambda work, with_cmdline, **_kw: (work(), None)[1])
        self.assertEqual(self.dialog().empty_reason.kind, loadreport.OUTCOME_NO_PROC)

    def test_a_collector_that_leaves_no_word_is_an_old_version(self):
        """df 는 3분 전에 모였는데 수집 기록(view/cycle.json)이 없다 - 그 수집기는 이 판이
        아니다 (cron 이 압축을 새로 푼 곳이 아닌 옛 자리를 부를 때)."""

        from smvwp import loadreport

        self.df_sample(minutes_ago=3)
        dialog = self.dialog()
        self.assertEqual(dialog.empty_reason.kind, loadreport.EMPTY_OLD_COLLECTOR)
        self.assertIn("setup_cron", dialog.summary.text())

    def test_a_collection_record_left_far_behind_the_df_is_an_old_version_too(self):
        """이 판의 수집이 한 번 돌고 그 뒤로는 옛 판만 돌았다 - 기록이 df 보다 한참 옛것."""

        import json

        from smvwp import cycle, loadreport

        with self.assertLogs("smvwp.cycle", "WARNING"):
            self.collect(lambda work, with_cmdline, **_kw: (work(), None)[1])
        path = cycle.timing_path(self.data_dir)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["finished_at"] = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
        path.write_text(json.dumps(payload), encoding="utf-8")
        self.df_sample(minutes_ago=2)
        self.assertEqual(self.dialog().empty_reason.kind, loadreport.EMPTY_OLD_COLLECTOR)

    def test_samples_outside_the_range_say_when_the_last_one_was(self):
        from smvwp import loadreport

        self.save(sample(hours_ago=24 * 40))     # 40일 전 - 기본 30일 밖
        dialog = self.dialog()
        self.assertEqual(dialog.empty_reason.kind, loadreport.EMPTY_OUT_OF_RANGE)
        self.assertIn("40", dialog.why_samples.text())
        self.assertEqual(dialog.hours_table.rowCount(), 0)

        dialog.range_combo.setCurrentIndex(2)    # 90일
        self.assertEqual(dialog.hours_table.rowCount(), 1)
        self.assertTrue(dialog.why_row.isHidden())

    def test_saved_but_not_here_points_at_the_data_folder(self):
        """수집은 '저장 (id N)' 이라는데 표에 한 벌도 없다 - 창과 수집이 다른 곳을 보는가."""

        from smvwp import loadreport

        self.collect()
        self.conn.execute("DELETE FROM server_samples")
        self.conn.commit()
        dialog = self.dialog()
        self.assertEqual(dialog.empty_reason.kind, loadreport.EMPTY_GONE)
        self.assertEqual(dialog.why_outcome.kind, "tier_normal")
        self.assertIn(str(self.data_dir), dialog.summary.text())

    def test_every_reason_and_outcome_has_words_in_both_languages(self):
        """까닭은 표에서 골라 부르므로 키가 글자 그대로 있지 않다 - 여기서 하나씩 본다."""

        from smvwp import i18n, loadreport
        from smvwp.gui import load_dialog

        # 저장함은 까닭이 아니고('저장했다는데 없음' 이 따로), 말 없음은 옛 판으로 간다.
        kinds = {value for name, value in vars(loadreport).items()
                 if name.startswith(("EMPTY_", "OUTCOME_")) and isinstance(value, str)}
        kinds -= {loadreport.OUTCOME_SAVED, loadreport.OUTCOME_NONE}
        self.assertEqual(kinds - set(load_dialog.WHY_KEYS), set())
        outcomes = {value for name, value in vars(loadreport).items()
                    if name.startswith("OUTCOME_") and isinstance(value, str)}
        self.assertEqual(outcomes - set(load_dialog.OUTCOME_CHIPS), set())
        self.addCleanup(i18n.set_language, i18n.KOREAN)
        for language in (i18n.KOREAN, i18n.ENGLISH):
            i18n.set_language(language)
            keys = list(load_dialog.WHY_KEYS.values()) + [key for key, _ in load_dialog.OUTCOME_CHIPS.values()]
            for key in keys:
                self.assertNotEqual(i18n.t(key), key, (language, key))

    def test_the_reasons_read_in_english_too(self):
        from smvwp import i18n

        i18n.set_language(i18n.ENGLISH)
        self.addCleanup(i18n.set_language, i18n.KOREAN)
        self.df_sample(minutes_ago=3)
        dialog = self.dialog()
        text = " ".join([dialog.summary.text(), dialog.why_collected.text(),
                         dialog.why_samples.text()])
        self.assertNotIn("load.", text)

    # -- 시간대 ---------------------------------------------------------
    def test_hours_are_listed(self):
        for hours in (1, 2, 3):
            self.save(sample(hours_ago=hours))
        dialog = self.dialog()
        self.assertEqual(dialog.hours_table.rowCount(), 3)

    def test_an_hour_we_were_scanning_shows_what_we_took(self):
        """그 시간에 우리가 있었는지가 안 보이면 한가함 안에 우리가 들어 있다는 걸 모른다 - 우리 칸이 말한다.
        (예전의 '(우리 스캔 섞임)' 은 주말 이어 돌기면 모든 줄에 붙어 아무것도 가르지 못했다, 2026-12-30.)"""

        from smvwp.gui.load_dialog import HOUR_OURS

        self.save(sample(hours_ago=1, busy=8.0, scanning=True), scanning=True)
        self.assertEqual(self.column(self.dialog().hours_table, HOUR_OURS), ["0.8%"])

    def test_a_quiet_hour_has_nothing_of_ours(self):
        from smvwp.gui.load_dialog import HOUR_OURS

        self.save(sample(hours_ago=1, busy=8.0))
        self.assertEqual(self.column(self.dialog().hours_table, HOUR_OURS), ["-"])

    def test_the_summary_does_not_leak_keys(self):
        self.save(sample(hours_ago=1, busy=10.0))
        self.save(sample(hours_ago=2, busy=60.0, scanning=True), scanning=True)
        self.assertNotIn("load.", self.dialog().summary.text())

    def test_the_busy_share_is_a_bar_not_just_a_number(self):
        """시간대 표가 숫자 넷뿐이라 어느 시간이 바빴는지 읽어야 알았다 - 다른 작업의 CPU 를
        막대로 (붐빈 시간은 주의 색)."""

        from smvwp.gui.widgets import CellDelegate

        self.save(sample(hours_ago=1, busy=10.0))
        self.save(sample(hours_ago=2, busy=60.0))
        dialog = self.dialog()
        from smvwp.gui.load_dialog import HOUR_OTHERS

        fractions = sorted(
            dialog.hours_table.item(row, HOUR_OTHERS).data(CellDelegate.BAR_ROLE)[0]
            for row in range(dialog.hours_table.rowCount())
        )
        self.assertAlmostEqual(fractions[0], 0.10, places=2)
        self.assertAlmostEqual(fractions[-1], 0.60, places=2)

    def test_the_busiest_job_fills_its_column(self):
        from smvwp.gui.widgets import CellDelegate

        self.save(sample(processes=[process(1, "virtuoso", "alice", 180.0),
                                    process(2, "calibre", "bob", 45.0)]))
        dialog = self.dialog(everything=True)
        bars = {dialog.jobs_table.item(row, 1).text(): dialog.jobs_table.item(row, 2).data(
            CellDelegate.BAR_ROLE)[0] for row in range(dialog.jobs_table.rowCount())}
        self.assertAlmostEqual(bars["virtuoso"], 1.0)
        self.assertAlmostEqual(bars["calibre"], 0.25)

    def test_our_job_wears_our_colour(self):
        """날짜별 그림에서 우리 스캔이던 색이 작업 표에서도 우리 스캔이다."""

        from smvwp.gui.widgets import CellDelegate

        self.save(sample(processes=[process(1, "virtuoso", "alice", 180.0),
                                    process(2, "python3", "me", 45.0, ours=True)]))
        table = self.dialog(everything=True).jobs_table
        kinds = {table.item(row, 0).text(): table.item(row, 2).data(CellDelegate.BAR_ROLE)[1]
                 for row in range(table.rowCount())}
        self.assertEqual(kinds, {"alice": "others", "me": "ours"})

    # -- 작업 -----------------------------------------------------------
    def test_jobs_are_listed_with_their_owner(self):
        self.save(sample(processes=[process(1, "virtuoso", "alice", 180.0)]))
        dialog = self.dialog(everything=True)
        self.assertIn("alice", self.column(dialog.jobs_table, 0))
        self.assertIn("virtuoso", " ".join(self.column(dialog.jobs_table, 1)))

    def test_our_own_processes_are_marked_not_hidden(self):
        """숨기면 '우리가 얼마나 쓰는지'를 못 본다. 다만 남의 것과 구분은 되어야 한다."""

        from smvwp import i18n

        self.save(sample(processes=[
            process(1, "virtuoso", "alice", 180.0),
            process(999, "du", "svc", 26.0, ours=True),
        ]))
        dialog = self.dialog()
        jobs = " ".join(self.column(dialog.jobs_table, 1))
        self.assertIn("du", jobs)
        self.assertIn(i18n.t("load.ours_suffix").strip(), jobs)

    def test_memory_sorting_brings_up_what_cpu_sorting_misses(self):
        """CPU 는 안 쓰면서 메모리만 물고 있는 작업은 CPU 정렬에 영영 안 잡힌다."""

        self.save(sample(processes=[
            process(1, "busy", "alice", 300.0, rss_kb=1000),
            process(2, "hog", "bob", 1.0, rss_kb=90_000_000),
        ]))
        dialog = self.dialog(everything=True)
        self.assertEqual(self.column(dialog.jobs_table, 1)[0].strip(), "busy")

        dialog.sort_combo.setCurrentIndex(1)   # 메모리 기준
        self.assertEqual(self.column(dialog.jobs_table, 1)[0].strip(), "hog")

    def test_the_command_line_rides_in_a_tooltip(self):
        """열을 하나 더 만들면 표가 안 읽힌다. 필요할 때만 보이게 둔다."""

        self.save(sample(processes=[process(1, "virtuoso", "alice", 10.0)]))
        dialog = self.dialog(everything=True)
        self.assertIn("virtuoso", dialog.jobs_table.item(0, 1).toolTip())

    # -- 우리 스캔이 얹은 것 (2026-12-08 "다른 작업은 기본으로 가리고") ----------
    def test_other_jobs_are_hidden_until_asked(self):
        from smvwp import i18n

        self.save(sample(processes=[
            process(1, "virtuoso", "alice", 180.0),
            process(999, "du", "svc", 26.0, ours=True),
        ]))
        dialog = self.dialog()
        self.assertFalse(dialog.others_check.isChecked())
        jobs = " ".join(self.column(dialog.jobs_table, 1))
        self.assertIn("du", jobs)
        self.assertNotIn("virtuoso", jobs)
        self.assertEqual(dialog.jobs_caption.text(), i18n.t("load.jobs_heading_ours"))

        dialog.others_check.setChecked(True)
        jobs = " ".join(self.column(dialog.jobs_table, 1))
        self.assertIn("virtuoso", jobs)
        self.assertIn("du", jobs)
        self.assertEqual(dialog.jobs_caption.text(), i18n.t("load.jobs_heading"))

    def test_our_jobs_are_not_pushed_out_by_bigger_ones(self):
        """전체 상위 30 에서 고르면 남의 큰 작업에 밀려 우리 것이 빠진다 - 따로 읽는다."""

        others = [process(index, f"sim{index:02d}", "alice", 100.0 + index) for index in range(1, 40)]
        self.save(sample(processes=others + [process(999, "du", "svc", 5.0, ours=True)]))
        dialog = self.dialog()
        jobs = self.column(dialog.jobs_table, 1)
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0].startswith("du"))

    def test_no_jobs_of_ours_says_so(self):
        from smvwp import i18n

        self.save(sample(processes=[process(1, "virtuoso", "alice", 180.0)]))
        dialog = self.dialog()
        self.assertEqual(dialog.jobs_table.rowCount(), 0)
        self.assertEqual(dialog.jobs_caption.text(), i18n.t("load.jobs_none_ours"))

    def test_the_hours_lead_with_our_scan_cpu(self):
        """시간대 표 첫 칸은 우리 스캔 CPU (서버 전체 대비) - 안 돈 시간대는 '-'."""

        from smvwp.gui.load_dialog import HOUR_OURS
        from smvwp.gui.widgets import CellDelegate

        self.save(sample(hours_ago=1, busy=10.0))
        self.save(sample(hours_ago=3, busy=60.0, scanning=True), scanning=True)
        dialog = self.dialog()
        cells = [dialog.hours_table.item(row, HOUR_OURS) for row in range(dialog.hours_table.rowCount())]
        bars = [cell.data(CellDelegate.BAR_ROLE) for cell in cells]
        self.assertEqual(sorted(cell.text() for cell in cells), sorted(["-", "0.8%"]))
        fraction = [bar for bar in bars if bar][0][0]
        self.assertAlmostEqual(fraction, 26.0 / 32 / 100, places=4)

    def test_the_impact_chips_put_with_and_without_side_by_side(self):
        from smvwp import i18n

        self.save(sample(hours_ago=1, busy=10.0))
        self.save(sample(hours_ago=2, busy=60.0, scanning=True), scanning=True)
        dialog = self.dialog()
        self.assertFalse(dialog.impact_row.isHidden())
        texts = [chip.text() for chip in dialog.impact_chips]
        self.assertEqual(texts[0], i18n.t("load.impact.ours", avg="0.8%", peak="0.8%"))
        self.assertEqual(texts[1], i18n.t("load.impact.busy", scan="60.0%", idle="10.0%"))
        self.assertIn("59.2%", texts[2])
        self.assertNotIn("load.", " ".join(texts))

    def test_no_scan_samples_say_so_in_one_chip(self):
        from smvwp import i18n

        self.save(sample(hours_ago=1, busy=10.0))
        dialog = self.dialog()
        self.assertEqual(dialog.impact_chips[0].text(), i18n.t("load.impact.no_scan"))
        self.assertTrue(all(chip.isHidden() for chip in dialog.impact_chips[1:]))

    def test_the_running_scan_shows_on_top_and_paints_its_strength(self):
        from datetime import datetime as _dt

        from smvwp import i18n, scan_now

        self.save(sample(hours_ago=1, busy=10.0))
        dialog = self.dialog()
        self.assertTrue(dialog.now_card.isHidden())
        moment = _dt.now(timezone.utc).isoformat()
        dialog.show_now(scan_now.Now(
            run_id="r", host="vm1", info={"triggered_by": "cron", "mode": "weekend", "volumes": 3,
                                          "workers": 8},
            live={"at": moment, "cpu_count": 32, "busy": 40.0, "ours": 160.0, "others": 35.0,
                  "processes": 4, "nfs_ops": 900.0}))
        self.assertFalse(dialog.now_card.isHidden())
        self.assertIn(i18n.t("now.chip.ours", pct="160", cores="1.6"), dialog.now_strip.chip_texts())
        settings = self.config.settings
        weekend = i18n.t("load.speed.weekend", volumes=settings.weekend_parallel_accounts,
                         workers=settings.checkpoint_workers)
        doing = [chip.text() for chip in dialog.speed_chips if chip.kind == "doing"]
        self.assertEqual(doing, [i18n.t("now.speed.planned", text=weekend)])
        dialog.show_now(None)
        self.assertTrue(dialog.now_card.isHidden())

    def test_it_fits_a_1080_screen_even_while_a_scan_runs(self):
        """1080 화면에서 쓸 수 있는 세로는 1000 남짓 - 지금 도는 스캔 카드가 서도 그 안."""

        from datetime import datetime as _dt

        from smvwp import scan_now

        self.save(sample(hours_ago=1, busy=10.0))
        self.save(sample(hours_ago=2, busy=60.0, scanning=True), scanning=True)
        dialog = self.dialog()
        moment = _dt.now(timezone.utc).isoformat()
        dialog.show_now(scan_now.Now(
            run_id="r", info={"triggered_by": "cron", "mode": "night", "volumes": 3, "workers": 8},
            live={"at": moment, "cpu_count": 32, "busy": 40.0, "ours": 160.0, "others": 35.0,
                  "processes": 4, "nfs_ops": 900.0},
            sample={"at": moment, "verdict": "ok", "verdict_text": "ok"}))
        self.assertLess(dialog.minimumSizeHint().height(), 900)
        self.assertLessEqual(dialog.minimumSizeHint().height(), dialog.height())

    # -- 마운트 ---------------------------------------------------------
    def on_accounts(self, *account_paths):
        """마운트 표는 켠 계정이 올라탄 마운트만 보인다 (2026-12-10) - 시험 계정을 그 위에 둔다."""

        self.config.accounts = [config_module.Account(name=f"acct{index}", path=path)
                                for index, path in enumerate(account_paths)]

    def test_mounts_are_listed(self):
        self.on_accounts("/mnt/caef1201/u1")
        self.save(sample(mounts=[mount("/mnt/caef1201")]))
        dialog = self.dialog()
        self.assertIn("/mnt/caef1201", self.column(dialog.mounts_table, 0))

    def test_other_peoples_mounts_are_not_read(self):
        """2026-12-10 "nfs 전 계정 마운트를 체크할 필요가 있나 - 53초 중 48초가 마운트"."""

        self.on_accounts("/mnt/a/u1")
        self.save(sample(mounts=[mount("/mnt/a"), mount("/home/bob", ops=90000)]))
        dialog = self.dialog()
        self.assertEqual(self.column(dialog.mounts_table, 0), ["/mnt/a"])

    def test_a_queue_bigger_than_the_round_trip_is_flagged(self):
        """그때 병렬을 줄이면 정확히 반대 처방이다 - 눈에 띄어야 한다."""

        from smvwp import i18n

        self.on_accounts("/mnt/a/u1")
        self.save(sample(mounts=[mount(rtt=0.1, queue=0.9)]))
        dialog = self.dialog()
        item = dialog.mounts_table.item(0, 3)
        self.assertEqual(item.toolTip(), i18n.t("load.queue_tip"))

    def test_a_healthy_mount_is_not_flagged(self):
        self.on_accounts("/mnt/a/u1")
        self.save(sample(mounts=[mount(rtt=0.9, queue=0.02)]))
        dialog = self.dialog()
        self.assertEqual(dialog.mounts_table.item(0, 3).toolTip(), "")

    def test_an_empty_mount_page_says_why(self):
        """표만 비어 있으면 NFS 가 놀았는지, 등록한 계정과 상관없는 마운트뿐인지 모른다."""

        from smvwp import i18n

        self.on_accounts("/mnt/a/u1")
        self.save(sample(mounts=[mount("/mnt/else", ops=500)]))
        dialog = self.dialog()
        self.assertEqual(dialog.mounts_table.rowCount(), 0)
        self.assertEqual(dialog.mounts_note.text(), i18n.t("load.mounts_none"))

    # -- 기간 -----------------------------------------------------------
    def test_the_range_narrows_what_is_read(self):
        self.save(sample(hours_ago=24 * 20))     # 20일 전
        self.save(sample(hours_ago=1))
        dialog = self.dialog()                   # 기본 7일
        self.assertEqual(dialog.hours_table.rowCount(), 1)

        dialog.range_combo.setCurrentIndex(1)    # 30일
        self.assertEqual(dialog.hours_table.rowCount(), 2)

    # -- 언어 -----------------------------------------------------------
    def test_english_does_not_leak_keys(self):
        from smvwp import i18n

        i18n.set_language(i18n.ENGLISH)
        self.addCleanup(i18n.set_language, i18n.KOREAN)
        self.save(sample(processes=[process(1, "virtuoso", "alice", 10.0)]))
        dialog = self.dialog()
        text = " ".join([
            dialog.summary.text(), dialog.jobs_note.text(), dialog.mounts_note.text()
        ])
        self.assertNotIn("load.", text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
