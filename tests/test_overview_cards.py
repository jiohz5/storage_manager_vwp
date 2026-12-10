"""상세 스캔 › 현황을 카드로 - 긴 회색 설명은 ⓘ 툴팁, 범례는 수를 단 알약 (시안 v2 4단계, 점검 3).

점검 3: "설명 문장이 회색 한 줄로 길게 3곳" - 완료 일정 위 순서 설명, 그 아래 시각 어림 설명,
계정별 위 측정 기간 설명 (그리고 범례 끝의 '칸의 폭은 …'). 화면에는 범례 알약과 일정 막대만
두고, 긴 말은 제목 옆 ⓘ 에 마우스를 올리면 보인다. 쪽은 한 판에 섞여 있던 것을 카드 넷으로
나눈다 - 한 바퀴(보라로 물듦) · 완료 일정 · 계정별 · 최근 밤들.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from smvwp.qt.QtWidgets import QLabel

from smvwp import i18n, scan_overview
from smvwp.scan_overview import DOING, DONE, UNSEEN, WAITING
from tests.test_gui_smoke import _app

LONG_KEYS = ("overview.schedule.hint", "overview.schedule.note", "overview.accounts.hint",
             "overview.legend.width")


class _Settings:
    detail_scan_window_start_hour = 22
    detail_scan_window_end_hour = 6
    detail_scan_weekend_through = False


def _overview(unseen: int = 1):
    now = datetime(2026, 12, 3, 1, 12)
    states = [DONE] * 4 + [DOING] * 3 + [WAITING] + [UNSEEN] * unseen
    accounts = []
    for index, state in enumerate(states):
        item = scan_overview.AccountCoverage(
            account_id=f"a{index}", name=f"acct{index}", state=state,
            done_dirs=100 if state == DONE else (40 if state == DOING else 0), total_dirs=100,
            last_completed_at=now - timedelta(days=index),
        )
        if state == UNSEEN:
            item.unavailable_reason = "missing"
        if state == WAITING:
            item.last_completed_at = None   # 한 번도 못 끝냄 - '아직 없음'
        accounts.append(item)
    night = scan_overview.Night(opens=now - timedelta(hours=3, minutes=12), closes=now + timedelta(hours=4, minutes=48))
    night.slots.append(scan_overview.Slot("a4", "acct4", now, now + timedelta(hours=2)))
    runs = [
        scan_overview.RunNight(now - timedelta(hours=3), None, "running", "cron", 300, 1),
        scan_overview.RunNight(now - timedelta(days=1, hours=3), now - timedelta(days=1) + timedelta(hours=4),
                               "completed", "cron", 1200, 3),
        scan_overview.RunNight(now - timedelta(days=2, hours=3), now - timedelta(days=2, hours=1),
                               "stopped", "cron", 400, 0),
    ]
    return scan_overview.Overview(
        now=now, running=True, pass_started_at=now - timedelta(days=2), pass_estimated=False,
        accounts=accounts, nights=[night], finish_at=now + timedelta(hours=2), beyond=False, runs=runs,
    )


class OverviewCardTests(unittest.TestCase):
    def setUp(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui.overview_page import OverviewPage

        self.page = OverviewPage()
        self.page.resize(1200, 900)
        self.page.show_overview(_overview(), _Settings())

    def tearDown(self):
        self.page.deleteLater()

    def shown_texts(self):
        return [label.text() for label in self.page.findChildren(QLabel) if not label.isHidden()]

    def test_long_explanations_are_not_lines_on_the_page(self):
        texts = "\n".join(self.shown_texts())
        for key in LONG_KEYS:
            with self.subTest(key=key):
                self.assertNotIn(i18n.t(key)[:20], texts)

    def test_long_explanations_live_in_info_tips(self):
        from smvwp.gui.shell import InfoTip

        tips = "\n".join(tip.toolTip() for tip in self.page.findChildren(InfoTip))
        for key in LONG_KEYS:
            with self.subTest(key=key):
                self.assertIn(i18n.t(key)[:20], tips)

    def test_the_legend_counts_each_state(self):
        chips = self.page.legend_chips
        self.assertIn("4", chips[DONE].text())
        self.assertIn("3", chips[DOING].text())
        self.assertIn("1", chips[WAITING].text())
        self.assertIn("1", chips[UNSEEN].text())
        self.assertFalse(chips[UNSEEN].isHidden())

    def test_no_unseen_chip_when_every_path_was_seen(self):
        self.page.show_overview(_overview(unseen=0), _Settings())
        self.assertTrue(self.page.legend_chips[UNSEEN].isHidden())

    def test_each_part_is_a_card(self):
        cards = self.page.cards
        self.assertEqual(list(cards), ["pass", "plan", "schedule", "accounts", "runs"])
        for name, card in cards.items():
            with self.subTest(card=name):
                self.assertEqual(card.objectName(), "card")
        self.assertEqual(cards["pass"].property("hue"), "scan")

    def test_the_plan_card_draws_seven_days_and_the_crontab(self):
        """스캔 일정 (2026-12-07) - 이레 막대, crontab 줄마다 알약, 줄 그대로는 ⓘ 에."""

        from smvwp import cron_status
        from tests.test_cron_status import COLLECTOR, NIGHTLY, _runner

        self.page.set_cron_status(cron_status.read_status(_runner(COLLECTOR + "\n" + NIGHTLY + "\n")))
        rows = self.page.week.rows()
        self.assertEqual(len(rows), 7)
        self.assertTrue(rows[0][2], "첫 줄이 오늘")
        self.assertEqual(rows[0][1][0][2], "night", "오늘 01:12 - 밤 시간 안")
        chips = self.page.cron_chips
        self.assertEqual(chips["collector"].text(), "수집 15분마다")
        self.assertEqual(chips["nightly"].text(), "밤 매일 22:00")
        self.assertEqual(chips["daytime"].kind, "soft", "낮 스캔을 안 하는 설정이면 없어도 된다")
        self.assertIn("smvwp_cli.py collect", self.page.plan_tip.toolTip())
        self.assertEqual(self.page.next_caption.text(), "밤 스캔 시간")
        self.assertIn("06:00 까지", self.page.next_value.text())
        self.assertIn("밤 세게", self.page.plan_legend["night"].text())
        self.assertTrue(self.page.plan_legend["day"].isHidden())
        tip = self.page.week.tip_of(0, 23.0)
        self.assertIn("22:00~24:00", tip)

    def test_each_night_says_how_it_ended_in_a_chip(self):
        from smvwp.gui.overview_widgets import Chip

        whys = [row[3] for row in self.page.run_rows]
        self.assertEqual(len(whys), 3)
        for chip in whys:
            self.assertIsInstance(chip, Chip)
        self.assertEqual([chip.kind for chip in whys], ["doing", "done", "stale"])

    def test_last_done_chips_fit_their_column(self):
        """'마지막 완료' 알약이 칸에 다 들어간다 - 칸 폭을 머리글로만 재 '아직 없음' 이
        '가직 없음' 처럼 잘렸다 - 칸 폭은 알약 폭에 맞췄지만 표의 칸 안쪽 여백(좌우 8)만큼
        칸 위젯이 좁아진다."""

        from smvwp.gui.overview_page import COL_LAST

        self.page.show()
        for _ in range(3):
            _app().processEvents()
        table = self.page.table
        for row in range(table.rowCount()):
            cell = table.cellWidget(row, COL_LAST)
            with self.subTest(row=row):
                self.assertGreaterEqual(cell.width(), cell.sizeHint().width())

    def test_no_translation_keys_leak(self):
        for text in self.shown_texts():
            with self.subTest(text=text):
                self.assertNotRegex(text, r"\boverview\.[a-z_.]+")

    def test_english_too(self):
        i18n.set_language("en")
        try:
            self.page.retranslate()
            texts = "\n".join(self.shown_texts())
            self.assertNotIn(i18n.t("overview.schedule.note")[:20], texts)
            self.assertIn("4", self.page.legend_chips[DONE].text())
        finally:
            i18n.set_language("ko")


class InfoTipTests(unittest.TestCase):
    def test_it_is_a_small_icon_with_the_text_as_tooltip(self):
        _app()
        from smvwp.gui.shell import InfoTip

        tip = InfoTip("긴 설명")
        self.assertEqual(tip.toolTip(), "긴 설명")
        self.assertLessEqual(tip.sizeHint().width(), 22)
        tip.set_text("다른 설명")
        self.assertEqual(tip.toolTip(), "다른 설명")
        self.assertFalse(tip.grab().isNull())


if __name__ == "__main__":
    unittest.main()
