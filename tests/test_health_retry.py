"""백업 대조를 못 읽으면 다시 해 본다 (`gui/scan_tab.ScanTab._refresh_health`) - 2026-12-13 외부 검토.

예전에는 대조를 **시작할 때** 입력 열쇠를 적어 두어, 한 번 실패하면 입력(끝난 세대 · 계정 설정)이
바뀔 때까지 - 보통 하루 - 다시 하지 않았다. 그동안 정리 지침의 백업 단계와 run 폴더의 백업 칸이
비었다. 이제 실패하면 열쇠를 지우고, 곧바로 되풀이하지 않게 1분 뒤에 다시 한다."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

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
            tab._on_health_ready(SimpleNamespace(items=[]))
            self.assertFalse(tab._health_failed)
            tab._refresh_health(snapshot())
            self.assertEqual(started.call_count, 2)
            tab._refresh_health(snapshot(generation=4))
            self.assertEqual(started.call_count, 3)       # 입력이 바뀌면 바로


if __name__ == "__main__":
    unittest.main()
