"""낮에 손으로 돌린 상세 스캔이 지금 얼마나 먹나 - top 기준 몇 %, 몇 위, 쓰는 CPU 중 몇 %.

2026-12-08 "우리 job 이 상세 스캐닝, 특히 낮에 수동 실행할 때 얼마나 부하를 먹는지 실시간으로 -
top 기준으로 상위라던지 몇 프로를 먹고 있고, 이게 다른 프로세스 중에 얼마나 지분인지".

스캔은 몇 초마다 우리 몫을 잰다 (`scan_now.LiveMeter`). 이제 모든 프로세스를 함께 읽어
- 우리 스캔(du 자식 · 볼륨 프로세스까지) 묶음을 하나로 쳤을 때 top 에서 몇 위인지,
- 지금 서버에서 쓰이는 CPU(모든 프로세스 합) 가운데 우리 몫이 몇 %인지,
- 상위 몇 개(누구의 무슨 작업)를 남긴다. 진행 보기 · 서버 부하 창이 알약과 막대로 보인다.
"""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import i18n, procstat, scan_now


def _load(pid, comm, cpu, ours=False, uid=1000):
    return procstat.ProcessLoad(pid=pid, comm=comm, cpu_percent=cpu, rss_kb=1, state="R",
                                uid=uid, is_ours=ours)


LOADS = [
    _load(10, "python3", 50.0, ours=True), _load(11, "du", 120.0, ours=True),
    _load(12, "du", 60.0, ours=True),
    _load(20, "matlab", 300.0, uid=2001), _load(21, "vcs", 150.0, uid=2002),
    _load(22, "sim", 90.0), _load(23, "sshd", 5.0), _load(24, "bash", 0.0),
]


class RankTests(unittest.TestCase):
    def setUp(self):
        names = {1000: "jioh", 2001: "alice", 2002: "bob"}
        patcher = patch.object(procstat, "user_name", side_effect=lambda uid: names.get(uid, str(uid)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_our_scan_counted_as_one_job_and_its_share_of_the_cpu_in_use(self):
        ranking = scan_now.rank_loads(LOADS)
        self.assertEqual(ranking["rank"], 2, "matlab 300% 다음 - 우리 셋을 합치면 230%")
        self.assertAlmostEqual(ranking["share"], 230.0 / 775.0 * 100, places=1)
        self.assertEqual(ranking["used"], 775.0)

    def test_the_top_list_puts_us_where_we_stand(self):
        top = scan_now.rank_loads(LOADS, limit=3)["top"]
        self.assertEqual([(entry["name"], entry["cpu"], entry["ours"]) for entry in top],
                         [("matlab", 300.0, False), ("python3", 230.0, True), ("vcs", 150.0, False),
                          ("sim", 90.0, False)])
        self.assertEqual(top[0]["user"], "alice")
        self.assertEqual(top[1]["count"], 3, "우리 묶음은 프로세스 수를 함께")

    def test_nothing_in_use_has_no_share(self):
        ranking = scan_now.rank_loads([_load(10, "python3", 0.0, ours=True), _load(20, "x", 0.0)])
        self.assertEqual(ranking["rank"], 1)
        self.assertIsNone(ranking["share"])


class MeterTests(unittest.TestCase):
    """몇 초마다 - 모든 프로세스를 두 번 읽은 차이로."""

    def test_the_meter_ranks_us_among_every_process(self):
        def info(pid, comm, ticks):
            return procstat.ProcInfo(pid=pid, comm=comm, state="R", ppid=1, cpu_ticks=ticks,
                                     rss_kb=1, threads=1, start_ticks=5, uid=1000)

        first = {10: info(10, "python3", 0), 11: info(11, "du", 0), 20: info(20, "matlab", 0),
                 21: info(21, "vcs", 0)}
        second = {10: info(10, "python3", 50), 11: info(11, "du", 150), 20: info(20, "matlab", 400),
                  21: info(21, "vcs", 100)}
        counters = procstat.SystemCounters(cpu_count=8, total_ticks=0, idle_ticks=0, iowait_ticks=0)
        later = procstat.SystemCounters(cpu_count=8, total_ticks=800, idle_ticks=100, iowait_ticks=0)
        meter = scan_now.LiveMeter()
        with patch.object(procstat, "available", return_value=True), \
                patch.object(procstat, "our_pids", return_value=[10, 11]), \
                patch.object(procstat, "snapshot", side_effect=[first, second]), \
                patch.object(procstat, "read_system_counters", side_effect=[counters, later]), \
                patch.object(procstat, "CLOCK_TICKS", 100), \
                patch("smvwp.nfsstat.available", return_value=False), \
                patch.object(scan_now.time, "monotonic", side_effect=[100.0, 101.0]):
            self.assertIsNone(meter.sample(), "처음은 견줄 것이 없다")
            live = meter.sample()
        self.assertEqual(live["ours"], 200.0)
        self.assertEqual(live["rank"], 2)
        self.assertAlmostEqual(live["share"], 200.0 / 700.0 * 100, places=1)
        self.assertEqual(live["top"][0]["name"], "matlab")


class _Gui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_gui_smoke import _app

        _app()

    def setUp(self):
        i18n.set_language("ko")
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.config = config_module.load_config(self.data_dir)

    def now(self):
        moment = datetime.now(timezone.utc).isoformat()
        return scan_now.Now(
            run_id="r", host="vm1", pid=10,
            info={"triggered_by": "gui", "daytime": True, "mode": "day", "volumes": 1, "allowed": 1,
                  "workers": 4, "engine": "walk", "started_at": moment},
            live={"at": moment, "cpu_count": 32, "busy": 40.0, "ours": 320.0, "others": 30.0,
                  "processes": 6, "nfs_ops": 2500.0, "rank": 2, "share": 25.0, "used": 1280.0,
                  "top": [{"name": "matlab", "user": "alice", "cpu": 600.0, "ours": False, "count": 1},
                          {"name": "python3", "user": "jioh", "cpu": 320.0, "ours": True, "count": 6}]},
            sample=None, working=[])


class ChipTests(_Gui):
    def test_top_percent_rank_and_share_as_chips(self):
        from smvwp.gui import now_strip

        chips = now_strip.load_chips(self.now())
        texts = [text for text, _kind, _tip in chips]
        self.assertIn(i18n.t("now.chip.ours", pct="320", cores="3.2"), texts)
        self.assertIn(i18n.t("now.chip.rank", rank=2), texts)
        self.assertIn(i18n.t("now.chip.share", pct="25"), texts)
        rank_tip = dict((text, tip) for text, _kind, tip in chips)[i18n.t("now.chip.rank", rank=2)]
        self.assertIn("matlab", rank_tip)
        self.assertIn("alice", rank_tip)

    def test_the_progress_window_draws_ours_others_and_idle(self):
        from smvwp.gui.scan_progress_dialog import ScanProgressDialog

        with patch("smvwp.gui.now_strip.NowReader.start", return_value=True):
            dialog = ScanProgressDialog(self.data_dir, self.config)
        self.addCleanup(dialog.done, 0)
        dialog.show_now(self.now())
        bar = dialog.now_strip.share_bar
        self.assertFalse(bar.isHidden())
        parts = bar.parts()
        self.assertEqual([part[:2] for part in parts], [(100, "accent"), (300, "neutral")],
                         "서버 32코어 중 우리 10% · 다른 작업 30% (1000 = 100%)")

    def test_the_scan_tab_line_stays_one_row(self):
        """상세 스캔 머리는 세로 예산이 빠듯하다 - 막대는 진행 보기 · 부하 창에만."""

        from smvwp.gui.now_strip import NowStrip

        strip = NowStrip(strength=False)
        self.addCleanup(strip.close)
        strip.show_now(self.now())
        self.assertIsNone(strip.share_bar)


if __name__ == "__main__":
    unittest.main()
