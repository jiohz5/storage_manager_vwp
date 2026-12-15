"""부하 시험이 도는 동안 낮 스캔이 비켜 선다 (`smvwp.loadtest_mark`, `LoadTest(make_way=True)`) -
2026-12-13.

판 .13.1 부터 낮에는 백업 계정을 재므로 평일 낮에는 매시 뜨는 낮 스캔이 돌고 있을 때가 많다.
부하 시험은 상세 스캔이 돌면 걸지 않고, 도중에 스캔이 시작되면 그 자리에서 멈춘다 (실기 T1211.4 가
6단계에서 멈춘 까닭). 그래서 부탁한 '평일 낮 깊은 시험' 이 걸리지 않거나 다음 정시에 끊겼다.

- 시험이 도는 동안 데이터 폴더에 표시를 두고, 낮 cron 실행은 그것을 보고 그 시각을 건너뛴다.
- 시작할 때 낮 cron 스캔이 돌고 있으면 (사람이 고르면) 안전 중지를 걸고, 멈추고 마무리까지
  끝나기를 기다린 뒤 건다. 밤 실행 · 사람이 연 스캔은 건드리지 않는다.
"""

import contextlib
import io
import json
import os
import socket
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from smvwp.qt.QtWidgets import QApplication
    HAVE_QT = QApplication is not None
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False

from smvwp import config as config_module
from smvwp import feedback, loadtest, loadtest_mark, loadwatch, nightly_scan, scan_lock
from tests.test_loadtest import FakeLanes, FakeMeter, World, big_server, finished_result, run_test, settings
from tests.test_scan_load import _ScanHarness


class Alive:
    """`scan_lock._pid_alive` 대신 - 이 장비의 스캔 프로세스가 살았나를 시험이 정한다
    (윈도에서 `os.kill(pid, 0)` 은 정말 죽인다)."""

    def __init__(self):
        self.alive = True

    def __call__(self, pid):
        return self.alive


class FakeDayScan:
    """낮 cron 스캔 흉내 - 안전 중지 요청을 보면 다음 기다림에 잠금을 놓고, 그다음 기다림에 끝난다
    (잠금을 놓은 뒤 요약 · 헬스체크 · 보고서를 남기는 마무리가 한 번 있다)."""

    def __init__(self, world, data_dir, alive, triggered_by=nightly_scan.TRIGGER_DAYTIME, stops=True):
        self.world = world
        self.data_dir = data_dir
        self.alive = alive
        self.stops = stops
        self.run_id = scan_lock.acquire_lock(data_dir, triggered_by)
        self.released_at = None
        self.ended_at = None
        world.scan = True

    def wait(self, seconds):
        self.world.now += seconds
        if not self.stops:
            return
        if self.released_at is None:
            if scan_lock.is_stop_requested(self.data_dir, self.run_id):
                scan_lock.release_lock(self.data_dir, self.run_id)
                self.world.scan = False
                self.released_at = self.world.now
        elif self.ended_at is None:
            self.alive.alive = False
            self.ended_at = self.world.now


def lock_test(world, data_dir, on_event=None, wait=None, **kwargs):
    """`scan_running` 을 넣지 않는다 - 진짜 잠금 파일을 본다."""

    config = config_module.AppConfig(settings=settings(), accounts=[])
    test = loadtest.LoadTest(
        data_dir, config, step_seconds=20, on_event=on_event, meter=FakeMeter(world),
        lanes_factory=lambda count: FakeLanes(world),
        lister=lambda path: [f"{path}/{n}" for n in range(20)] if path.count("/") < 2 else [],
        clock=world.clock, wait=wait or world.wait, groups=[["/a"], ["/b"]], **kwargs)
    return test, test.run()


class _DataDirCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name)
        self.alive = Alive()
        patcher = patch.object(scan_lock, "_pid_alive", self.alive)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_mark(self, host="other-host", pid=4321, age=0.0, deep=True):
        beat = datetime.now(timezone.utc) - timedelta(seconds=age)
        path = loadtest_mark.mark_path(self.data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"host": host, "pid": pid, "deep": deep, "started_at": beat.isoformat(),
                                    "beat_at": beat.isoformat()}), encoding="utf-8")


class MakeWayTests(_DataDirCase):
    def test_a_day_scan_is_asked_to_stop_and_the_test_waits_until_it_has_finished_up(self):
        world = World()
        scan = FakeDayScan(world, self.data_dir, self.alive)
        events = []

        def note(kind, payload):
            if kind == "yield":
                events.append(("yield", payload["state"], world.now))
            elif kind == "phase":
                events.append(("phase", payload["phase"], world.now))
            elif kind == "step" and payload["step"].key == "base":
                events.append(("base", None, world.now))

        _test, result = lock_test(world, self.data_dir, on_event=note, wait=scan.wait, make_way=True)
        self.assertEqual(result.end, loadtest.END_DONE)
        asked = scan_lock.read_stop_request(self.data_dir)
        self.assertEqual((asked["run_id"], asked["by"]), (scan.run_id, loadtest.YIELD_BY))
        states = [state for kind, state, _ in events if kind == "yield"]
        self.assertEqual(states, [loadtest.YIELD_ASKED, loadtest.YIELD_FINISHING, loadtest.YIELD_CLEAR])
        self.assertEqual(events[0][:2], ("phase", "yield"))
        # 바탕은 낮 스캔이 마무리까지 끝난 뒤에야 잰다
        base_at = next(at for kind, _state, at in events if kind == "base")
        self.assertGreaterEqual(base_at, scan.ended_at)
        self.assertTrue(result.steps)

    def test_without_the_persons_choice_a_running_scan_still_keeps_the_test_off(self):
        world = World()
        scan = FakeDayScan(world, self.data_dir, self.alive)
        _test, result = lock_test(world, self.data_dir, wait=scan.wait)
        self.assertEqual(result.end, loadtest.END_SCAN)
        self.assertIsNone(scan_lock.read_stop_request(self.data_dir))
        self.assertTrue(scan_lock.is_locked(self.data_dir))

    def test_night_and_hand_started_scans_are_never_stopped_by_a_test(self):
        for trigger in ("cron", "terminal", "gui"):
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            data_dir = Path(folder.name)
            world = World()
            scan = FakeDayScan(world, data_dir, self.alive, triggered_by=trigger)
            _test, result = lock_test(world, data_dir, wait=scan.wait, make_way=True)
            self.assertEqual(result.end, loadtest.END_SCAN, trigger)
            self.assertIsNone(scan_lock.read_stop_request(data_dir), trigger)
            self.assertEqual(result.steps, [], trigger)

    def test_it_gives_up_after_fifteen_minutes(self):
        world = World()
        scan = FakeDayScan(world, self.data_dir, self.alive, stops=False)
        states = []
        _test, result = lock_test(world, self.data_dir, wait=scan.wait, make_way=True,
                                  on_event=lambda kind, payload: states.append(payload.get("state"))
                                  if kind == "yield" else None)
        self.assertEqual(result.end, loadtest.END_SCAN)
        self.assertEqual(states[-1], loadtest.YIELD_TIMEOUT)
        self.assertGreaterEqual(world.now, loadtest.YIELD_WAIT_SECONDS)
        self.assertLess(world.now, loadtest.YIELD_WAIT_SECONDS + 2 * loadtest.YIELD_POLL_SECONDS)

    def test_stop_while_waiting_ends_the_test_without_measuring(self):
        world = World()
        scan = FakeDayScan(world, self.data_dir, self.alive, stops=False)
        holder = {}

        def note(kind, payload):
            if kind == "yield" and payload["state"] == loadtest.YIELD_ASKED:
                holder["test"].request_stop()

        config = config_module.AppConfig(settings=settings(), accounts=[])
        test = loadtest.LoadTest(self.data_dir, config, step_seconds=20, on_event=note, meter=FakeMeter(world),
                                 lanes_factory=lambda count: FakeLanes(world), lister=lambda path: [],
                                 clock=world.clock, wait=scan.wait, groups=[["/a"]], make_way=True)
        holder["test"] = test
        result = test.run()
        self.assertEqual(result.end, loadtest.END_STOPPED)
        self.assertIsNone(result.baseline)

    def test_a_scan_a_person_starts_while_waiting_is_left_alone(self):
        world = World()
        scan = FakeDayScan(world, self.data_dir, self.alive)
        taken = {}

        def wait(seconds):
            scan.wait(seconds)
            if scan.released_at is not None and "run" not in taken:
                taken["run"] = scan_lock.acquire_lock(self.data_dir, "terminal")
                self.alive.alive = True
                world.scan = True

        states = []
        _test, result = lock_test(world, self.data_dir, wait=wait, make_way=True,
                                  on_event=lambda kind, payload: states.append(payload.get("state"))
                                  if kind == "yield" else None)
        self.assertEqual(result.end, loadtest.END_SCAN)
        self.assertEqual(states[-1], loadtest.YIELD_TAKEN)
        self.assertEqual(scan_lock.read_stop_request(self.data_dir)["run_id"], scan.run_id)

    def test_only_the_daytime_trigger_yields(self):
        self.assertEqual(loadtest.DAY_TRIGGER, nightly_scan.TRIGGER_DAYTIME)
        self.assertTrue(loadtest.yields(SimpleNamespace(triggered_by="daytime")))
        for trigger in ("cron", "terminal", "gui", ""):
            self.assertFalse(loadtest.yields(SimpleNamespace(triggered_by=trigger)))
        self.assertFalse(loadtest.yields(None))


class MarkTests(_DataDirCase):
    def test_the_mark_is_there_while_the_test_runs_and_gone_after(self):
        world = World()
        seen = []

        def note(kind, payload):
            if kind == "step":
                seen.append(loadtest_mark.running(self.data_dir))

        _test, result, _made = run_test(world, self.data_dir, on_event=note, deep=False)
        self.assertEqual(result.end, loadtest.END_DONE)
        self.assertTrue(seen)
        self.assertTrue(all(item is not None for item in seen))
        self.assertEqual(seen[0]["host"], socket.gethostname())
        self.assertEqual(seen[0]["pid"], os.getpid())
        self.assertFalse(loadtest_mark.mark_path(self.data_dir).exists())

    def test_the_mark_is_cleared_even_when_the_test_does_not_run_or_breaks(self):
        world = World()
        world.scan = True
        _test, result, _made = run_test(world, self.data_dir)
        self.assertEqual(result.end, loadtest.END_SCAN)
        self.assertFalse(loadtest_mark.mark_path(self.data_dir).exists())

        def broken(count):
            raise RuntimeError("갈래를 못 띄움")

        config = config_module.AppConfig(settings=settings(), accounts=[])
        world = World()
        test = loadtest.LoadTest(self.data_dir, config, step_seconds=20, meter=FakeMeter(world),
                                 lanes_factory=broken, scan_running=lambda: False, lister=lambda path: [],
                                 clock=world.clock, wait=world.wait, groups=[["/a"]])
        self.assertEqual(test.run().end, loadtest.END_ERROR)
        self.assertFalse(loadtest_mark.mark_path(self.data_dir).exists())

    def test_the_mark_keeps_beating_through_a_long_test(self):
        """깊은 시험은 한 시간 남짓 - 맥박이 끊겨 낡은 표시로 보이면 낮 스캔이 끼어든다."""

        world = World()
        beats = []
        real = loadtest_mark.Mark.write

        def spy(mark):
            beats.append(world.now)
            real(mark)

        with patch.object(loadtest_mark.Mark, "write", spy):
            _test, result, _made = run_test(world, self.data_dir)
        self.assertEqual(result.end, loadtest.END_DONE)
        self.assertGreater(world.now, 4 * loadtest_mark.BEAT_SECONDS)
        gaps = [later - earlier for earlier, later in zip(beats, beats[1:])]
        self.assertLess(max(gaps), loadtest_mark.STALE_SECONDS / 2)
        self.assertGreaterEqual(min(gaps), loadtest_mark.BEAT_SECONDS)   # 3초 표본마다 쓰지는 않는다

    def test_a_dead_or_silent_mark_does_not_hold_the_day_scan_back(self):
        self.write_mark(host="other-host", age=60)
        self.assertEqual(loadtest_mark.running(self.data_dir)["host"], "other-host")
        self.write_mark(host="other-host", age=loadtest_mark.STALE_SECONDS + 30)
        self.assertIsNone(loadtest_mark.running(self.data_dir))          # 맥박이 멈춘 다른 장비의 것
        self.write_mark(host=socket.gethostname(), pid=4321, age=5)
        self.alive.alive = False
        self.assertIsNone(loadtest_mark.running(self.data_dir))          # 이 장비의 죽은 PID
        self.alive.alive = True
        self.assertIsNotNone(loadtest_mark.running(self.data_dir))
        loadtest_mark.mark_path(self.data_dir).write_text("{반쯤", encoding="utf-8")
        self.assertIsNone(loadtest_mark.running(self.data_dir))

    def test_only_our_own_mark_is_cleared(self):
        mark = loadtest_mark.Mark(self.data_dir)
        mark.write()
        self.write_mark(host="other-host")        # 그사이 다른 장비의 시험이 덮어씀
        mark.clear()
        self.assertTrue(loadtest_mark.mark_path(self.data_dir).exists())

    def test_the_cron_log_says_whose_test(self):
        self.write_mark(host="vwp07", pid=99, deep=True)
        self.assertEqual(loadtest_mark.describe(loadtest_mark.running(self.data_dir)),
                         "장비 vwp07 · PID 99 · 깊은 시험")


class DayCronStepsAsideTests(_ScanHarness, unittest.TestCase):
    # 2026-11-30 은 월요일.
    MONDAY_NOON = datetime(2026, 11, 30, 12, 0)

    def setUp(self):
        super().setUp()
        self.config.settings.detail_scan_weekend_through = False
        patcher = patch.object(loadwatch.VolumeGate, "POLL_SECONDS", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_mark(self, age=0.0):
        beat = datetime.now(timezone.utc) - timedelta(seconds=age)
        path = loadtest_mark.mark_path(self.data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"host": "other-host", "pid": 7, "deep": True, "started_at": beat.isoformat(),
                                    "beat_at": beat.isoformat()}), encoding="utf-8")

    def test_the_day_cron_skips_its_hour_while_a_load_test_runs(self):
        self.write_mark()
        with patch.object(nightly_scan, "_generate_reports") as reports:
            summary = self._run(now=self.MONDAY_NOON, triggered_by=nightly_scan.TRIGGER_DAYTIME)
        self.assertFalse(summary.started)
        self.assertIn("부하 시험", summary.reason)
        self.assertIn("other-host", summary.reason)
        self.assertIsNone(scan_lock.read_lock(self.data_dir))
        reports.assert_not_called()

    def test_a_stale_mark_does_not_stop_the_day_cron(self):
        self.write_mark(age=loadtest_mark.STALE_SECONDS + 60)
        summary = self._run(now=self.MONDAY_NOON, triggered_by=nightly_scan.TRIGGER_DAYTIME)
        self.assertTrue(summary.started)

    def test_the_night_run_is_never_held_back(self):
        """밤 실행은 22시에 한 번 뜬다 - 건너뛰면 그 밤을 통째로 잃는다."""

        self.write_mark()
        summary = self._run(now=datetime(2026, 11, 30, 23, 0))
        self.assertTrue(summary.started)


class CommandTests(unittest.TestCase):
    def test_the_terminal_test_stops_a_day_scan_and_says_so(self):
        import smvwp_cli

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        data_dir = Path(folder.name)
        config_module.save_config(data_dir, config_module.AppConfig(settings=settings(), accounts=[]))
        result = finished_result()
        result.spec = big_server().to_dict()
        told = {}

        class Fake:
            def __init__(self, *args, on_event=None, make_way=False, **kwargs):
                self.on_event = on_event
                told["make_way"] = make_way

            def run(self):
                self.on_event("phase", {"phase": "yield", "key": None, "index": 0, "seconds": 900})
                for state, waited in ((loadtest.YIELD_ASKED, 0), (loadtest.YIELD_FINISHING, 25),
                                      (loadtest.YIELD_CLEAR, 40)):
                    self.on_event("yield", {"state": state, "run_id": "abcdef0123", "waited": waited})
                return result

            def request_stop(self):
                pass

        out = io.StringIO()
        with patch.object(loadtest, "LoadTest", Fake), patch.object(feedback, "active", lambda: False), \
                contextlib.redirect_stdout(out):
            code = smvwp_cli.command_loadtest(SimpleNamespace(data_dir=str(data_dir), seconds=None, deep=True))
        said = out.getvalue()
        self.assertEqual(code, 0, said)
        self.assertTrue(told["make_way"])
        self.assertIn("낮 스캔(run abcdef01)이 도는 중 - 안전 중지를 요청했습니다", said)
        self.assertIn("마무리(요약 · 헬스체크 · 보고서)를 기다립니다 (25초째)", said)
        self.assertIn("낮 스캔이 멈췄습니다 (40초 기다림) - 시험을 시작합니다", said)


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class DialogTests(_DataDirCase):
    def setUp(self):
        super().setUp()
        from tests.test_loadtest_dialog import _app

        _app()
        accounts = []
        for name in ("a", "b"):
            path = self.data_dir / "accounts" / name
            path.mkdir(parents=True)
            accounts.append(config_module.Account(name=name, path=str(path)))
        self.data = self.data_dir / "data"
        self.data.mkdir()
        self.config = config_module.AppConfig(settings=config_module.Settings(), accounts=accounts)
        config_module.save_config(self.data, self.config)
        groups = patch("smvwp.loadtest.volume_groups", return_value=[[account.path] for account in accounts])
        groups.start()
        self.addCleanup(groups.stop)

    def dialog(self):
        from smvwp.gui.loadtest_dialog import LoadTestDialog

        dialog = LoadTestDialog(self.data, self.config)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_a_day_scan_can_be_stopped_from_the_start_button(self):
        run_id = scan_lock.acquire_lock(self.data, nightly_scan.TRIGGER_DAYTIME)
        dialog = self.dialog()
        self.assertEqual(dialog.start_btn.text(), "낮 스캔 멈추고 시작")
        self.assertIn(run_id[:8], dialog.start_btn.toolTip())
        with patch.object(dialog._runner, "start") as started:
            dialog.start()
        self.assertEqual(started.call_args.args, (loadtest.DEFAULT_STEP_SECONDS, False, True))
        dialog._on_event("phase", {"phase": "yield", "key": None, "index": 0, "seconds": 900})
        self.assertEqual(dialog.live.state_chip.text(), "낮 스캔 멈추는 중")
        dialog._on_event("yield", {"state": loadtest.YIELD_FINISHING, "run_id": run_id, "waited": 20})
        self.assertEqual(dialog.live.state_chip.text(), "낮 스캔 마무리 기다림")
        scan_lock.release_lock(self.data, run_id)
        dialog._runner.finished.emit(None)
        self.assertEqual(dialog.start_btn.text(), "시작")       # 끝나면 단추 말도 지금 잠금대로

    def test_a_day_scan_that_starts_after_the_window_opened_needs_a_second_press(self):
        dialog = self.dialog()
        self.assertEqual(dialog.start_btn.text(), "시작")
        scan_lock.acquire_lock(self.data, nightly_scan.TRIGGER_DAYTIME)
        with patch.object(dialog._runner, "start") as started:
            dialog.start()
            started.assert_not_called()
            self.assertEqual(dialog.start_btn.text(), "낮 스캔 멈추고 시작")
            self.assertIn("낮 스캔이 막 시작됐습니다", dialog.note.text())   # 말이 바뀐 것을 알리고
            dialog.start()
        self.assertEqual(started.call_args.args[2], True)

    def test_a_night_scan_keeps_the_plain_refusal(self):
        scan_lock.acquire_lock(self.data, "cron")
        dialog = self.dialog()
        self.assertEqual(dialog.start_btn.text(), "시작")
        with patch.object(dialog._runner, "start") as started:
            dialog.start()
        started.assert_not_called()
        self.assertIn("상세 스캔이 도는 중", dialog.note.text())


if __name__ == "__main__":
    unittest.main()
