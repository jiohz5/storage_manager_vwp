"""백업 대조를 못 읽으면 다시 해 본다 (`gui/scan_tab.ScanTab._refresh_health`) - 2026-12-13 외부 검토.

예전에는 대조를 **시작할 때** 입력 열쇠를 적어 두어, 한 번 실패하면 입력(끝난 세대 · 계정 설정)이
바뀔 때까지 - 보통 하루 - 다시 하지 않았다. 그동안 정리 지침의 백업 단계와 run 폴더의 백업 칸이
비었다. 이제 실패하면 열쇠를 지우고, 곧바로 되풀이하지 않게 1분 뒤에 다시 한다.

스캔이 도는 동안 지난 바퀴의 대조를 받았을 때도 같다 (2026-12-29) - 스캔이 끝나며 새 대조를 남겨도 입력은
더 바뀌지 않으므로, 다시 보지 않으면 다음 날까지 옛것을 보인다."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import health
from tests.test_gui_smoke import HAVE_QT, _GuiCase


def snapshot(generation=3):
    return SimpleNamespace(accounts=[SimpleNamespace(account_id="a1", last_completed_generation=generation)])


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class HealthRetryTests(_GuiCase):
    def tab(self):
        from smvwp.gui.scan_tab import ScanTab

        tab = ScanTab(self.data_dir, lambda: self.config)
        self.addCleanup(tab.deleteLater)
        self.now = 1000.0
        tab._clock = lambda: self.now
        return tab

    def test_a_failed_check_is_tried_again_after_a_minute(self):
        from smvwp.gui import scan_tab

        tab = self.tab()
        with patch.object(tab._health_worker, "start") as started, patch.object(tab, "_draw_pages"):
            tab._refresh_health(snapshot())
            self.assertEqual(started.call_count, 1)
            tab._refresh_health(snapshot())
            self.assertEqual(started.call_count, 1)       # 같은 입력이면 다시 읽지 않는다
            tab._on_health_failed("NFS 가 잠깐 못 읽음")
            self.assertTrue(tab._health_failed)
            tab._refresh_health(snapshot())
            self.assertEqual(started.call_count, 1)       # 곧바로는 아니고
            self.now += scan_tab.HEALTH_RETRY_SECONDS
            tab._refresh_health(snapshot())
            self.assertEqual(started.call_count, 2)       # 1분 뒤에 같은 입력으로 다시
            tab._on_health_ready(health.HealthSummary(items=[]))
            self.assertFalse(tab._health_failed)
            tab._refresh_health(snapshot())
            self.assertEqual(started.call_count, 2)
            tab._refresh_health(snapshot(generation=4))
            self.assertEqual(started.call_count, 3)       # 입력이 바뀌면 바로

    def test_a_check_of_the_last_lap_is_looked_at_again_until_the_scan_leaves_a_new_one(self):
        from smvwp.gui import scan_tab

        tab = self.tab()
        older = health.HealthSummary(items=[], older=frozenset({"a1"}))
        with patch.object(tab._health_worker, "start") as started, patch.object(tab, "_draw_pages") as drawn:
            tab._refresh_health(snapshot())
            for looked in (2, 3):
                tab._on_health_ready(older)
                tab._refresh_health(snapshot())
                self.assertEqual(started.call_count, looked - 1)
                self.now += scan_tab.HEALTH_RETRY_SECONDS
                tab._refresh_health(snapshot())
                self.assertEqual(started.call_count, looked)
            self.assertEqual(drawn.call_count, 1, "같은 것이면 다시 그리지 않는다")
            tab._on_health_ready(health.HealthSummary(items=[]))
            self.assertEqual(drawn.call_count, 2)
            self.now += scan_tab.HEALTH_RETRY_SECONDS
            tab._refresh_health(snapshot())
            self.assertEqual(started.call_count, 3)       # 새 대조를 받았으면 그만

    def test_a_busy_database_is_not_taken_for_a_new_answer(self):
        """못 읽은 것을 지난 결과로 답하면, 새 바퀴를 견준 것인 줄 알고 다음 바퀴까지 다시 보지 않았다."""

        import sqlite3

        from smvwp.gui import scan_tab

        tab = self.tab()
        before = health.HealthSummary(items=[])
        with patch.object(tab, "_draw_pages"), \
                patch.object(tab._health_worker, "start", side_effect=tab._health_worker._run) as started, \
                patch("smvwp.health.check_all", side_effect=[before, sqlite3.OperationalError("database is locked"),
                                                             health.HealthSummary(items=[])]):
            tab._refresh_health(snapshot(generation=3))
            tab._refresh_health(snapshot(generation=4))
            self.assertIs(tab._health_summary, before)      # 그동안은 지난 것을 보인다
            self.now += scan_tab.HEALTH_RETRY_SECONDS
            tab._refresh_health(snapshot(generation=4))
            self.assertEqual(started.call_count, 3)
            self.assertIsNot(tab._health_summary, before)


if __name__ == "__main__":
    unittest.main()
