"""지금 도는 상세 스캔 - 무슨 스캔이 몇으로 어디를, 우리가 얼마나 얹었나 (`scan_now`).

2026-12-08 실기:

- "진행 보기를 누르면 주간·야간 스캔이 몇으로 지금 어딜 하는지 보였으면" - 병렬로 돌면 '지금
  이 경로' 는 아예 안 남았다 (`set_current_target` 은 작업자 하나일 때만).
- "지금은 밤이 아닌데 '밤 스캔 도는 중' 은 등록만 된 거지?" - 아니다, 정말 도는 것이었다. 옆 칸
  제목이 무슨 스캔이든 '밤' 이라고 적었다.
- "상세 스캔 실행 쪽에도 부하(CPU) 설정이 보였으면 - 세팅하고 바로 실행", "실행 중에 얼마나
  추가 부하가 생기는지 눈으로".
- "부하 모니터링에도 우리 스토리지 작업이 주는 영향 - 다른 작업은 기본으로 가리고".
"""

import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import config as config_module
from smvwp import cron_status, i18n, nightly_scan, procstat, scan_now
from tests import support

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - PyQt5 없는 환경
    HAVE_QT = False


def _write(folder: Path, name: str, **body) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    body.setdefault("written_at", datetime.now(timezone.utc).isoformat())
    (folder / name).write_text(json.dumps(body), encoding="utf-8")


class _Board(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.board = scan_now.Board()
        self.addCleanup(self.board.end)


class BoardTests(_Board):
    def test_begin_leaves_a_file_the_window_reads(self):
        """무슨 스캔이 몇으로 - 부모 파일 하나로 창이 읽는다."""

        self.board.begin(self.data_dir, "run-1", triggered_by="daytime", daytime=True,
                         volumes=2, allowed=2, workers=4, mode="day")
        now = scan_now.read(self.data_dir)
        self.assertIsNotNone(now)
        self.assertEqual(now.run_id, "run-1")
        self.assertEqual(now.triggered_by, "daytime")
        self.assertTrue(now.daytime)
        self.assertEqual(now.info["volumes"], 2)
        self.assertEqual(now.info["workers"], 4)
        self.assertEqual(now.pid, os.getpid())

    def test_each_worker_thread_shows_where_it_is(self):
        """병렬이면 '지금 이 경로' 가 여럿이다 - 작업자마다 한 줄, 끝나면 빠진다."""

        self.board.begin(self.data_dir, "run-1")
        started = threading.Event()
        release = threading.Event()

        def worker(path):
            self.board.working("a1", "proj", path)
            started.set()
            release.wait(5)
            self.board.idle()

        thread = threading.Thread(target=worker, args=("/p/t/02_run",))
        thread.start()
        self.assertTrue(started.wait(5))
        self.board.working("a1", "proj", "/p/t/01_run")
        self.board.flush()
        now = scan_now.read(self.data_dir)
        self.assertEqual([item.path for item in now.working], ["/p/t/01_run", "/p/t/02_run"])
        self.assertEqual({item.account for item in now.working}, {"proj"})
        self.assertIsNotNone(now.working[0].seconds())

        release.set()
        thread.join(5)
        self.board.flush()
        self.assertEqual([item.path for item in scan_now.read(self.data_dir).working], ["/p/t/01_run"])

    def test_workers_only_touch_memory_until_the_flush(self):
        """작업자는 체크포인트마다 파일을 쓰지 않는다 - NFS 위다."""

        self.board.begin(self.data_dir, "run-1")
        with patch("smvwp.atomic.write_json") as write:
            for index in range(50):
                self.board.working("a1", "proj", f"/p/{index}")
                self.board.idle()
            self.assertEqual(write.call_count, 0)

    def test_update_reaches_the_file(self):
        """밤 안전장치가 동시 볼륨을 낮추면 '지금 허용' 이 바뀐다."""

        self.board.begin(self.data_dir, "run-1", volumes=4, allowed=4)
        self.board.update(allowed=2)
        self.board.flush()
        self.assertEqual(scan_now.read(self.data_dir).info["allowed"], 2)

    def test_end_removes_the_file(self):
        self.board.begin(self.data_dir, "run-1")
        self.assertTrue(list(scan_now.now_dir(self.data_dir).glob("*.json")))
        self.board.end()
        self.assertEqual(list(scan_now.now_dir(self.data_dir).glob("*.json")), [])
        self.assertIsNone(scan_now.read(self.data_dir))
        self.assertFalse(self.board.active)

    def test_a_new_run_sweeps_what_dead_runs_left(self):
        """죽은 프로세스의 파일은 다음 실행이 치운다 (데이터 폴더의 우리 파일)."""

        folder = scan_now.now_dir(self.data_dir)
        _write(folder, "old-1.json", run_id="old", role="run")
        self.board.begin(self.data_dir, "run-2")
        names = sorted(path.name for path in folder.glob("*.json"))
        self.assertEqual(len(names), 1)
        self.assertNotIn("old-1.json", names)

    def test_a_server_sample_summary_rides_along(self):
        from smvwp import servermon

        self.board.begin(self.data_dir, "run-1")
        sample = servermon.ServerSample(
            sampled_at=datetime.now(timezone.utc).isoformat(), interval_seconds=120.0, cpu_count=32,
            cpu_busy_percent=40.0, scan_cpu_percent=320.0, scan_process_count=5)
        verdict = type("Verdict", (), {"level": "watch", "text": "주의"})()
        self.board.server_sample(sample, verdict)
        self.board.flush()
        body = scan_now.read(self.data_dir).sample
        self.assertEqual(body["verdict"], "watch")
        self.assertEqual(body["ours"], 320.0)
        self.assertAlmostEqual(body["others"], 30.0)


class ReadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.folder = scan_now.now_dir(self.data_dir)

    def test_nothing_running_is_none(self):
        self.assertIsNone(scan_now.read(self.data_dir))

    def test_a_stale_file_is_a_dead_process(self):
        """2분 넘게 안 고쳐진 파일 - 죽은 프로세스다. '도는 중' 으로 읽지 않는다."""

        old = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        _write(self.folder, "h-1.json", run_id="r", role="run", written_at=old)
        self.assertIsNone(scan_now.read(self.data_dir))

    def test_volume_processes_of_the_same_run_join_the_parent(self):
        """볼륨마다 프로세스면 자식 파일에 그 작업자들이 재는 곳이 있다."""

        _write(self.folder, "h-1.json", run_id="r", role="run", pid=1, host="h",
               begun_at="2026-12-08T01:00:00+00:00", info={"triggered_by": "cron", "volumes": 2})
        _write(self.folder, "h-2.json", run_id="r", role="group", pid=2, info={"group": "vol_a"},
               working=[{"account": "proj", "account_id": "a1", "path": "/a/x"}])
        _write(self.folder, "h-3.json", run_id="r", role="group", pid=3, info={"group": "vol_b"},
               working=[{"account": "beta", "account_id": "b1", "path": "/b/y"}])
        _write(self.folder, "h-9.json", run_id="other", role="group", pid=9,
               working=[{"account": "ghost", "account_id": "g", "path": "/g"}])
        now = scan_now.read(self.data_dir)
        self.assertEqual(now.triggered_by, "cron")
        self.assertEqual(now.processes, 3)
        self.assertEqual([(item.account, item.path, item.group) for item in now.working],
                         [("beta", "/b/y", "vol_b"), ("proj", "/a/x", "vol_a")])

    def test_a_broken_file_is_skipped(self):
        self.folder.mkdir(parents=True)
        (self.folder / "h-1.json").write_text("{not json", encoding="utf-8")
        _write(self.folder, "h-2.json", run_id="r", role="run", info={"volumes": 1})
        self.assertEqual(scan_now.read(self.data_dir).info["volumes"], 1)


class SwappedFileTests(_Board):
    """쓰는 쪽이 파일을 갈아 끼우는 순간 - 윈도우는 '권한 없음', NFS 는 'Stale file handle' 로 한 번 실패한다.

    2026-12-30: 그 한 번을 '도는 스캔 없음' 으로 답했다. '바쁠 때만 떨어지는 시험' 으로 알던 것이 이것이었다."""

    def read(self, failures):
        real, calls = Path.read_text, []

        def swapped(path, *args, **kwargs):
            # 앞 시험이 남긴 스레드의 읽기는 세지 않는다 - 실패할 횟수를 먼저 써 버렸다 (2027-01-02, 자동 시험)
            if self.data_dir not in path.parents:
                return real(path, *args, **kwargs)
            calls.append(path)
            if len(calls) <= failures:
                raise PermissionError(13, "swapped")
            return real(path, *args, **kwargs)

        with patch.object(Path, "read_text", swapped):
            return scan_now.read(self.data_dir)

    def test_it_is_read_again(self):
        self.board.begin(self.data_dir, "run-1", triggered_by="cron")
        now = self.read(failures=1)
        self.assertIsNotNone(now, "한 번 못 읽었다고 아무것도 안 돈다고 했다")
        self.assertEqual(now.run_id, "run-1")

    def test_a_file_that_never_opens_does_not_hold_the_window(self):
        self.board.begin(self.data_dir, "run-1", triggered_by="cron")
        started = time.monotonic()
        self.assertIsNone(self.read(failures=99))
        self.assertLess(time.monotonic() - started, 1.0)

    def test_a_failed_write_is_tried_again(self):
        """못 적은 판은 다음 번(5초 뒤)에 다시 - 30초 뒤의 심장 박동까지 옛 판을 보이지 않는다."""

        self.board.begin(self.data_dir, "run-1", triggered_by="cron")
        self.board.working("a1", "proj", "/p/t/01_run")
        with patch.object(scan_now.atomic, "write_json", side_effect=PermissionError(13, "open elsewhere")):
            self.board.flush(force=False)
        self.board.flush(force=False)
        self.assertEqual([item.path for item in scan_now.read(self.data_dir).working], ["/p/t/01_run"])


class LiveTests(unittest.TestCase):
    def test_others_is_the_busy_share_minus_ours(self):
        """우리 몫은 top 기준(코어 하나 = 100) - 코어 수로 나눠 서버 전체 바쁨에서 뺀다."""

        live = scan_now.summarize_live(cpu_count=32, busy=40.0, iowait=1.0, ours=320.0,
                                       processes=6, nfs_ops=1234.0, seconds=5.0)
        self.assertAlmostEqual(live["others"], 30.0)
        self.assertEqual(live["ours"], 320.0)
        self.assertEqual(live["processes"], 6)

    def test_others_never_goes_below_zero(self):
        live = scan_now.summarize_live(cpu_count=4, busy=10.0, iowait=0.0, ours=100.0,
                                       processes=1, nfs_ops=None, seconds=5.0)
        self.assertEqual(live["others"], 0.0)
        self.assertIsNone(live["nfs_ops"])

    def test_read_pids_reads_only_those_pids(self):
        """몇 초마다는 우리 그룹 몇 개만 읽는다 - 서버 표본처럼 모든 프로세스를 읽지 않는다."""

        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            fields = [str(index) for index in range(3, 53)]
            fields[0], fields[1] = "R", "1"
            fields[14 - 3], fields[15 - 3] = "70", "30"
            for pid in (11, 12, 13):
                (proc / str(pid)).mkdir()
                (proc / str(pid) / "stat").write_text(f"{pid} (du) " + " ".join(fields))
            with patch.object(procstat, "PROC", proc):
                found = procstat.read_pids([11, 13, 99])
        self.assertEqual(sorted(found), [11, 13])
        self.assertEqual(found[11].cpu_ticks, 100)


class PlannedModeTests(unittest.TestCase):
    """'지금 실행' 을 누르면 어느 세기로 도나 - 상세 스캔 머리가 그 알약을 칠한다."""

    def setUp(self):
        self.settings = config_module.Settings()

    def test_a_weekday_afternoon_is_day_strength(self):
        self.assertEqual(nightly_scan.planned_mode(self.settings, datetime(2026, 12, 7, 14, 0)),
                         nightly_scan.MODE_DAY)

    def test_a_weekday_night_is_night_strength(self):
        self.assertEqual(nightly_scan.planned_mode(self.settings, datetime(2026, 12, 7, 23, 0)),
                         nightly_scan.MODE_NIGHT)

    def test_a_friday_night_is_weekend_strength(self):
        self.assertEqual(nightly_scan.planned_mode(self.settings, datetime(2026, 12, 11, 23, 0)),
                         nightly_scan.MODE_WEEKEND)


class ScanWritesTheBoardTests(unittest.TestCase):
    """실제 스캔 흐름 - 도는 동안 판이 있고, 작업자마다 재는 곳이 적히고, 끝나면 치운다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data_dir = root / "data"
        self.account_path = root / "acct"
        self.account_path.mkdir(parents=True)
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_DU
        self.config.settings.checkpoint_workers = 4
        config_module.add_account(self.config, "big_account", str(self.account_path),
                                  data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)
        self.top_dirs = [f"{self.account_path}/dir{n}" for n in range(1, 9)]
        self.seen = []
        self._lock = threading.Lock()

    def _du(self, command, **kwargs):
        if command[-1] == "true" or "find" in command:
            return support.completed(command)
        time.sleep(0.15)   # 작업자가 겹치게
        scan_now.BOARD.flush()
        now = scan_now.read(self.data_dir)
        with self._lock:
            self.seen.append(now)
        return support.completed(command, stdout=f"100\t{command[-1]}\n")

    def _run(self, hour):
        with patch("smvwp.detail_scan.subprocess.run", side_effect=self._du):
            return nightly_scan.run_nightly_scan(
                self.data_dir, self.config, triggered_by="gui", bypass_window=True,
                clock=lambda: datetime(2026, 8, 24, hour, 0),
                top_level_lister=lambda path: list(self.top_dirs),
                baseline_warmup_seconds=0.0)

    def test_the_board_says_what_how_many_and_where(self):
        summary = self._run(hour=23)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        seen = [now for now in self.seen if now is not None]
        self.assertEqual(len(seen), len(self.top_dirs))
        info = seen[0].info
        self.assertEqual(info["triggered_by"], "gui")
        self.assertEqual(info["workers"], 4)
        self.assertEqual(info["mode"], nightly_scan.MODE_NIGHT)
        self.assertGreaterEqual(info["volumes"], 1)
        paths = {item.path for now in seen for item in now.working}
        self.assertTrue(paths <= set(self.top_dirs))
        self.assertGreater(len(paths), 1)
        self.assertEqual({item.account for now in seen for item in now.working}, {"big_account"})
        self.assertGreater(max(len(now.working) for now in seen), 1, "작업자 넷이 겹쳐 보여야 합니다")

    def test_the_board_is_cleared_after_the_run(self):
        self._run(hour=23)
        self.assertEqual(list(scan_now.now_dir(self.data_dir).glob("*.json")), [])
        self.assertIsNone(scan_now.read(self.data_dir))
        self.assertFalse(scan_now.BOARD.active)

    def test_a_daytime_run_says_day_and_uses_day_workers(self):
        """낮에 창에서 연 실행은 낮 세기 - 판에도 그렇게 적힌다 (머리 알약과 같은 판정)."""

        self.config.settings.daytime_walk_workers = 2
        self._run(hour=14)
        info = [now for now in self.seen if now is not None][0].info
        self.assertEqual(info["mode"], nightly_scan.MODE_DAY)
        self.assertTrue(info["daytime"])
        self.assertEqual(info["workers"], 2)
        self.assertEqual(info["mode"], nightly_scan.planned_mode(self.config.settings,
                                                                 datetime(2026, 8, 24, 14, 0)))


@unittest.skipUnless(HAVE_QT, "PyQt5 없음")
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

    def now(self, **info) -> "scan_now.Now":
        base = {"triggered_by": "daytime", "daytime": True, "mode": "day", "volumes": 2, "allowed": 2,
                "workers": 4, "engine": "walk", "started_at": "2026-12-08T05:00:00+00:00"}
        base.update(info)
        moment = datetime.now(timezone.utc).isoformat()
        return scan_now.Now(
            run_id="r", host="vm1", pid=10, info=base,
            live={"at": moment, "cpu_count": 32, "busy": 40.0, "ours": 320.0, "others": 30.0,
                  "processes": 6, "nfs_ops": 2500.0},
            sample={"at": moment, "verdict": "ok", "verdict_text": "여유"},
            working=[scan_now.Working("proj", "a1", "/p/t/01_run", since=moment),
                     scan_now.Working("beta", "b1", "/b/x", since=moment)])


class StatusTitleTests(_Gui):
    def test_a_daytime_run_is_not_called_a_night_scan(self):
        """낮에 '밤 스캔 도는 중' 이 떠서 등록만 된 것인지 헷갈렸다."""

        from smvwp.gui.scan_tab import BannerState
        from smvwp.gui.shell import ScanStatusCard

        card = ScanStatusCard()
        self.addCleanup(card.close)
        card.show_state(None, BannerState(running=True, kind="daytime"), 22)
        self.assertEqual(card.title.text(), "낮 스캔 도는 중")
        card.show_state(None, BannerState(running=True, kind="cron"), 22)
        self.assertEqual(card.title.text(), "밤 스캔 도는 중")
        card.show_state(None, BannerState(running=True, kind="gui"), 22)
        self.assertNotIn("밤", card.title.text())

    def test_the_kind_comes_from_the_running_row(self):
        from smvwp.scan_headline import running_kind

        self.assertEqual(running_kind({"status": "running", "triggered_by": "daytime"}), "daytime")
        self.assertEqual(running_kind({"status": "completed", "triggered_by": "cron"}), "")
        self.assertEqual(running_kind(None, mine=True), "gui")


class NowStripTests(_Gui):
    def test_the_card_around_it_grows_when_chips_arrive_before_it_is_shown(self):
        """창을 열며 읽은 것을 보이기 전에 채우면 카드가 높이를 0 으로 기억해 알약이 눌려 겹쳤다."""

        from smvwp.qt.QtWidgets import QFrame, QLabel, QVBoxLayout

        from smvwp.gui.now_strip import NowStrip

        card = QFrame()
        self.addCleanup(card.close)
        box = QVBoxLayout(card)
        box.addWidget(QLabel("x"))
        strip = NowStrip()
        box.addWidget(strip)
        before = card.minimumSizeHint().height()
        strip.show_now(self.now())
        chip = strip.chips[0].minimumSizeHint().height()
        self.assertGreaterEqual(card.minimumSizeHint().height(), before + 2 * chip)


class ProgressDialogNowTests(_Gui):
    def dialog(self):
        from smvwp.gui.scan_progress_dialog import ScanProgressDialog

        with patch("smvwp.gui.now_strip.NowReader.start", return_value=True):
            dialog = ScanProgressDialog(self.data_dir, self.config)
        self.addCleanup(dialog.done, 0)
        return dialog

    def test_it_shows_what_how_many_and_where(self):
        dialog = self.dialog()
        dialog.show_now(self.now())
        texts = " ".join(dialog.now_strip.chip_texts())
        self.assertIn("낮 스캔", texts)
        self.assertIn(i18n.t("now.chip.volumes", count=2), texts)
        self.assertIn(i18n.t("now.chip.workers", count=4), texts)
        self.assertIn(i18n.t("now.chip.ours", pct="320", cores="3.2"), texts)
        table = dialog.working_table
        self.assertEqual(table.rowCount(), 2)
        self.assertEqual({table.item(row, 1).text() for row in range(2)}, {"/p/t/01_run", "/b/x"})

    def test_nothing_running_says_so(self):
        dialog = self.dialog()
        dialog.show_now(None)
        self.assertEqual(dialog.now_strip.chip_texts(), [i18n.t("now.none")])
        self.assertTrue(dialog.working_table.isHidden())

    def test_it_reads_again_every_few_seconds_while_open(self):
        dialog = self.dialog()
        self.assertTrue(dialog._now_timer.isActive())
        dialog.done(0)
        self.assertFalse(dialog._now_timer.isActive())


class ScanTabHeadTests(_Gui):
    def tab(self):
        from smvwp.gui.scan_tab import ScanTab

        tab = ScanTab(self.data_dir, lambda: self.config)
        self.addCleanup(tab.shutdown)
        tab.retranslate()
        return tab

    def doing(self, tab):
        return [chip.text() for chip in tab.status_card.speed_chips if chip.kind == "doing"]

    def test_the_strength_sits_next_to_run_now(self):
        """세팅하고 바로 실행 - 세기 알약 셋과 '스캔 세기' 단추가 실행 단추 곁에."""

        tab = self.tab()
        self.assertEqual(len(tab.status_card.speed_chips), 3)
        self.assertEqual(tab.status_card.speed_btn.text(), i18n.t("now.speed.btn"))
        settings = self.config.settings
        texts = " ".join(chip.text() for chip in tab.status_card.speed_chips)
        self.assertIn(i18n.t("load.speed.day", volumes=settings.daytime_parallel_volumes,
                             workers=settings.daytime_walk_workers), texts)

    def test_the_strength_run_now_would_use_is_painted(self):
        tab = self.tab()
        settings = self.config.settings
        tab.show_speed(clock=lambda: datetime(2026, 12, 7, 14, 0))
        day = i18n.t("load.speed.day", volumes=settings.daytime_parallel_volumes,
                     workers=settings.daytime_walk_workers)
        self.assertEqual(self.doing(tab), [i18n.t("now.speed.planned", text=day)])
        tab.show_speed(clock=lambda: datetime(2026, 12, 7, 23, 0))
        night = i18n.t("load.speed.night", volumes=settings.nightly_parallel_accounts,
                       workers=settings.checkpoint_workers)
        self.assertEqual(self.doing(tab), [i18n.t("now.speed.planned", text=night)])

    def test_while_running_our_extra_load_shows_and_the_running_strength_is_painted(self):
        tab = self.tab()
        self.assertTrue(tab.status_card.now_strip.isHidden())
        tab._running = True
        tab._on_now_ready(self.now(mode="weekend", daytime=False))
        self.assertFalse(tab.status_card.now_strip.isHidden())
        texts = " ".join(tab.status_card.now_strip.chip_texts())
        self.assertIn(i18n.t("now.chip.ours", pct="320", cores="3.2"), texts)
        self.assertIn(i18n.t("now.chip.others", pct="30"), texts)
        self.assertEqual(len(self.doing(tab)), 1)
        self.assertIn("주말", self.doing(tab)[0])
        self.assertIn(i18n.t("now.speed.running_tip"), [c for c in tab.status_card.speed_chips if c.kind == "doing"][0].toolTip())

        tab._running = False
        tab._on_now_ready(None)
        self.assertTrue(tab.status_card.now_strip.isHidden())

    def test_the_strength_chips_keep_their_own_width(self):
        """cron 줄이 비어 숨으면 알약 셋이 줄을 다 차지해 늘어났다."""

        from smvwp.qt.QtWidgets import QApplication

        tab = self.tab()
        tab.status_card.show_cron("")
        tab.resize(1300, 700)
        tab.show()
        self.addCleanup(tab.hide)
        QApplication.processEvents()
        for chip in tab.status_card.speed_chips:
            self.assertLessEqual(chip.width(), chip.sizeHint().width() + 2)
        for left, right in zip(tab.status_card.speed_chips, tab.status_card.speed_chips[1:]):
            self.assertLessEqual(right.x() - left.geometry().right(), 12, "알약 사이가 벌어졌습니다")

    def test_saving_the_strength_tells_the_window(self):
        tab = self.tab()
        heard = []
        tab.speed_saved.connect(lambda: heard.append(True))
        with patch("smvwp.gui.speed_dialog.SpeedDialog.exec", return_value=1):
            tab._open_speed()
        self.assertEqual(heard, [True])
        with patch("smvwp.gui.speed_dialog.SpeedDialog.exec", return_value=0):
            tab._open_speed()
        self.assertEqual(heard, [True])



class CronThreadTests(_Gui):
    """crontab 을 읽는 작업 스레드가 탭(위젯)을 쥐지 않는다.

    스레드의 일이 탭의 메서드(`self._load_cron_status`)라 스레드가 탭을 쥐었다. 탭을 놓은 뒤에도
    `crontab -l` 이 아직 돌면 마지막 참조가 그 스레드에 남고, 끝날 때 탭이 **주 스레드 밖에서**
    지워졌다 - 표의 Qt 타이머가 주 스레드 목록에 매달린 채 남아 다음 이벤트 처리에서 세그폴트
    (리눅스 PySide6, CI 2026-12-17 - gdb `QTimerInfoList::activateTimers`). 실기에서도 창을 닫는
    순간 crontab 이 느리면 같은 일이 난다."""

    def slow_crontab(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def read(*args, **kwargs):
            gate.wait(10)
            return cron_status.CronStatus(available=True, collector=True, nightly=True)

        patcher = patch.object(cron_status, "read_status", read)
        patcher.start()
        self.addCleanup(patcher.stop)
        return gate

    def cron_threads(self):
        return [thread for thread in threading.enumerate() if thread.name == "smvwp-cron-check"]

    def test_a_dropped_tab_is_freed_while_crontab_is_still_being_read(self):
        import gc
        import weakref

        from smvwp.gui.scan_tab import ScanTab

        self.slow_crontab()
        tab = ScanTab(self.data_dir, lambda: self.config)
        tab.shutdown()
        self.assertTrue(self.cron_threads(), "crontab 읽기가 아직 돌아야 합니다")
        alive = weakref.ref(tab)
        del tab
        gc.collect()
        self.assertIsNone(alive(), "crontab 을 읽는 스레드가 탭을 쥐고 있습니다")

    def test_what_was_read_reaches_the_tab_on_the_next_refresh(self):
        from smvwp.gui.scan_tab import ScanTab

        gate = self.slow_crontab()
        tab = ScanTab(self.data_dir, lambda: self.config)
        self.addCleanup(tab.shutdown)
        self.assertIsNone(tab._cron_status)
        gate.set()
        for thread in self.cron_threads():
            thread.join(5)
        tab.refresh()
        self.assertTrue(tab._cron_status.nightly)
        # 다시 읽기도 된다 (읽는 중 표시가 풀렸다).
        tab._check_cron_async()
        self.assertTrue(self.cron_threads() or tab._cron_read.fresh)



if __name__ == "__main__":  # pragma: no cover
    unittest.main()
