"""화면 스레드가 멈춘 때와 자리를 남기는가 (`smvwp.gui.stall_watch`)."""

import logging
import os
import sys
import threading
import time
import unittest
from unittest.mock import patch

from smvwp.gui import stall_watch


class StallWatchTests(unittest.TestCase):
    def watch(self):
        watch = stall_watch.StallWatch(stall_seconds=0.15, check_seconds=0.02)
        thread = threading.Thread(target=watch._watch, daemon=True)
        thread.start()
        self.addCleanup(watch.stop)
        return watch

    def busy_screen_work(self, seconds):
        time.sleep(seconds)   # 화면 스레드가 NFS 를 읽느라 굳은 것

    def test_a_stall_is_logged_with_how_long_and_where(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with patch.object(stall_watch, "_PACKAGE_DIR", here), \
                self.assertLogs("smvwp.gui.stall_watch", "WARNING") as logs:
            watch = self.watch()
            self.busy_screen_work(0.5)
            watch.beat()
            deadline = time.monotonic() + 2
            while not watch.stalls and time.monotonic() < deadline:
                time.sleep(0.02)
        self.assertEqual(len(watch.stalls), 1)
        seconds, at = watch.stalls[0]
        self.assertGreaterEqual(seconds, 0.4)
        self.assertIn("busy_screen_work", at)
        self.assertIn(stall_watch.STALL_PREFIX, logs.output[0])

    def short_first_step(self, seconds):
        time.sleep(seconds)

    def long_second_step(self, seconds):
        time.sleep(seconds)

    def wait_for_stall(self, watch):
        deadline = time.monotonic() + 3
        while not watch.stalls and time.monotonic() < deadline:
            time.sleep(0.02)

    def test_the_place_it_stayed_longest_is_named_not_the_first(self):
        """실기 '화면 멈춤 41.8초 - load_dialog.py:193 _build_ui' - 콤보 상자를 붙이는 줄이다.
        멈춘 첫 순간만 떠서, 나머지 40초를 어디서 보냈는지는 몰랐다 (2026-12-07)."""

        here = os.path.dirname(os.path.abspath(__file__))
        with patch.object(stall_watch, "_PACKAGE_DIR", here), \
                self.assertLogs("smvwp.gui.stall_watch", "WARNING") as logs:
            watch = self.watch()
            self.short_first_step(0.3)
            self.long_second_step(1.0)
            watch.beat()
            self.wait_for_stall(watch)
        self.assertEqual(len(watch.stalls), 1)
        _seconds, at = watch.stalls[0]
        self.assertIn("long_second_step", at)
        self.assertNotIn("short_first_step", at)
        self.assertIn("처음 ", logs.output[0])
        self.assertIn("short_first_step", logs.output[0])

    def other_work(self, stop):
        while not stop.is_set():
            time.sleep(0.01)   # 다른 스레드가 이 도구 안에서 일하는 중

    def test_a_long_stall_says_what_the_other_threads_were_doing(self):
        here = os.path.dirname(os.path.abspath(__file__))
        stop = threading.Event()
        worker = threading.Thread(target=self.other_work, args=(stop,), name="smvwp-test-writer",
                                  daemon=True)
        worker.start()
        self.addCleanup(stop.set)
        with patch.object(stall_watch, "_PACKAGE_DIR", here), \
                patch.object(stall_watch, "OTHERS_AFTER_SECONDS", 0.3), \
                patch.object(stall_watch, "OTHERS_KEPT", 50), \
                self.assertLogs("smvwp.gui.stall_watch", "WARNING") as logs:
            watch = self.watch()
            self.busy_screen_work(0.8)
            watch.beat()
            self.wait_for_stall(watch)
        self.assertIn("다른 일: ", logs.output[0])
        self.assertIn("smvwp-test-writer test_stall_watch.py:", logs.output[0])
        self.assertIn("other_work", logs.output[0])
        self.assertNotIn("smvwp-stall-watch", logs.output[0])

    def test_a_whole_process_freeze_is_told_apart(self):
        """지켜보는 스레드도 못 깼다면 화면 코드 탓이 아니다 (GIL · 스왑 · NFS)."""

        here = os.path.dirname(os.path.abspath(__file__))
        watch = stall_watch.StallWatch(stall_seconds=0.15, check_seconds=0.02)

        class SlowWake:
            """세 번째로 깰 때 0.7초 늦는 지켜보기 - 프로세스가 통째로 멈춘 것처럼."""

            def __init__(self):
                self.calls = 0
                self.event = threading.Event()

            def wait(self, timeout):
                self.calls += 1
                if self.calls == 3:
                    time.sleep(0.7)
                return self.event.wait(timeout)

            def set(self):
                self.event.set()

        watch._stop = SlowWake()
        self.addCleanup(watch.stop)
        with patch.object(stall_watch, "_PACKAGE_DIR", here), \
                self.assertLogs("smvwp.gui.stall_watch", "WARNING") as logs:
            threading.Thread(target=watch._watch, daemon=True).start()
            self.busy_screen_work(0.9)
            watch.beat()
            self.wait_for_stall(watch)
        self.assertIn(f"({stall_watch.FROZEN_MARK} ", logs.output[0])

    def test_a_short_freeze_still_says_what_the_other_threads_were_doing(self):
        """2026-12-07 실기: `화면 멈춤 1.6초 (프로세스 전체 1.2초)` 가 여러 번 - 다른 스레드는
        3초 넘게 멈춰야 떴기 때문에, GIL 을 쥔 쪽이 누구인지 몰랐다. 그 자리는 코드에도 붙는다."""

        from smvwp import feedback

        here = os.path.dirname(os.path.abspath(__file__))
        stop = threading.Event()
        worker = threading.Thread(target=self.other_work, args=(stop,), name="smvwp-test-hog",
                                  daemon=True)
        worker.start()
        self.addCleanup(stop.set)
        watch = stall_watch.StallWatch(stall_seconds=0.15, check_seconds=0.02)

        class SlowWake:
            def __init__(self):
                self.calls = 0
                self.event = threading.Event()

            def wait(self, timeout):
                self.calls += 1
                if self.calls == 3:
                    time.sleep(0.7)
                return self.event.wait(timeout)

            def set(self):
                self.event.set()

        watch._stop = SlowWake()
        self.addCleanup(watch.stop)
        records = []
        handler = logging.Handler()
        handler.emit = records.append
        log = logging.getLogger("smvwp.gui.stall_watch")
        log.addHandler(handler)
        self.addCleanup(log.removeHandler, handler)
        with patch.object(stall_watch, "_PACKAGE_DIR", here), \
                patch.object(stall_watch, "OTHERS_KEPT", 50):
            threading.Thread(target=watch._watch, daemon=True).start()
            self.busy_screen_work(0.9)
            watch.beat()
            self.wait_for_stall(watch)
        message = records[-1].getMessage()
        self.assertIn(f"({stall_watch.FROZEN_MARK} ", message)
        self.assertIn("smvwp-test-hog test_stall_watch.py:", message)
        line = next(number for number, text in enumerate(
            open(__file__, encoding="utf-8").read().splitlines(), 1)
            if "다른 스레드가 이 도구 안에서 일하는 중" in text)
        code = feedback.code_for(records[-1])
        self.assertIn("-" + feedback.site_code("tests/test_stall_watch.py", line) + "-", code)

    def test_a_screen_only_stall_is_not_called_a_freeze(self):
        watch = stall_watch.StallWatch()
        stuck = stall_watch._Stuck(0.0)
        stuck.sample(sys._getframe())
        stuck.frozen = 0.3
        with self.assertLogs("smvwp.gui.stall_watch", "WARNING") as logs:
            watch.report_stuck(41.8, stuck)
        self.assertIn("화면 멈춤 41.8초 - ", logs.output[0])
        self.assertNotIn(stall_watch.FROZEN_MARK, logs.output[0])

    def test_the_code_carries_the_place(self):
        """터미널의 `[SM W-…]` 만 넘겨받아도 멈춘 자리를 푼다 - 남긴 줄 뒤 다섯 글자."""

        from smvwp import feedback

        here = os.path.dirname(os.path.abspath(__file__))
        with patch.object(stall_watch, "_PACKAGE_DIR", here):
            stuck = stall_watch._Stuck(0.0)
            stuck.sample(sys._getframe())   # 멈춤-시험-자리
        line = next(number for number, text in enumerate(
            open(__file__, encoding="utf-8").read().splitlines(), 1)
            if "멈춤-시험-자리" in text and "next(" not in text)
        records = []
        handler = logging.Handler()
        handler.emit = records.append
        log = logging.getLogger("smvwp.gui.stall_watch")
        log.addHandler(handler)
        self.addCleanup(log.removeHandler, handler)
        stall_watch.StallWatch().report_stuck(41.8, stuck)
        code = feedback.code_for(records[-1])
        self.assertIn("-" + feedback.site_code("tests/test_stall_watch.py", line) + "-", code)
        self.assertTrue(code.endswith("-41.8"), code)

    def test_a_quiet_screen_logs_nothing(self):
        watch = self.watch()
        for _ in range(10):
            watch.beat()
            time.sleep(0.03)
        self.assertEqual(watch.stalls, [])

    def test_startup_marks_are_logged_once(self):
        stall_watch.started(time.monotonic() - 3)
        self.addCleanup(lambda: setattr(stall_watch, "_started_at", None))
        with self.assertLogs("smvwp.gui.stall_watch", "INFO") as logs:
            self.assertGreaterEqual(stall_watch.mark("홈 데이터"), 3)
            self.assertIsNone(stall_watch.mark("홈 데이터"))
        self.assertEqual(len(logs.output), 1)
        self.assertIn("창 시작 뒤 홈 데이터까지 3.", logs.output[0])


if __name__ == "__main__":
    unittest.main()
