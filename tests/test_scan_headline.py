"""상세 스캔 맨 위의 '지금 상태' - 무슨 말을 할지(`scan_headline`)와 그 카드(`gui/status_card`).

2027-01 점검에서 나온 것: 카드에 '시작 … · 야간 시간창 아님 (…) · 직전 스캔 CPU: 평균 640% · 최대 1150%
(top 기준, 코어 1개=100%) · 장비 전체의 20.0% | 메모리 최대 …' 한 줄이 늘 서 있었다.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from smvwp import i18n, scan_headline
from tests.test_gui_smoke import HAVE_QT, _app, _GuiCase


def latest(**fields):
    row = {"run_id": "n", "status": "completed", "triggered_by": "cron", "started_at": "2026-12-22T13:00:00+00:00",
           "ended_at": "2026-12-22T19:00:00+00:00", "current_path": None, "current_account_id": None,
           "cpu_top_percent_avg": 640.4, "cpu_top_percent_peak": 1150.6, "cpu_system_percent_avg": 20.02,
           "rss_peak_kb": 1_500_000, "memory_peak_percent": 1.2}
    row.update(fields)
    return row


def account(name="a", done=0, total=0, pending=0, runs=None):
    return SimpleNamespace(account_id=name, baseline_done=done, baseline_total=total, pending_baseline_count=pending,
                           current_dirs=total, runs=runs, baseline_estimate=None)


def snapshot(**fields):
    base = dict(is_running=False, accounts=[], window_description="야간 시간창 아님 (22:00 ~ 06:00)", pass_started_at=None,
                night=None, history=None, live=None, recent=None, latest_run=latest())
    base.update(fields)
    return SimpleNamespace(**base)


class UsageTests(unittest.TestCase):
    """직전 스캔이 이 장비를 얼마나 썼나 - 알약에는 장비의 몇 %, `top` 과 견줄 셈은 툴팁에."""

    def tearDown(self):
        i18n.set_language("ko")

    def test_no_run_or_an_old_row_is_empty_not_a_crash(self):
        """옛 DB 에는 이 열들이 없다 - 그때 창이 죽으면 안 된다."""

        for row in (None, {}, {"cpu_top_percent_avg": None, "cpu_top_percent_peak": None, "cpu_system_percent_avg": None}):
            self.assertEqual(scan_headline.usage_facts(row), [])

    def test_the_chip_is_short_and_the_tip_has_the_numbers(self):
        cpu, memory = scan_headline.usage_facts(latest())
        self.assertIn("20%", cpu.text)
        self.assertNotIn("640", cpu.text)
        self.assertIn("640", cpu.tip)
        self.assertIn("1151", cpu.tip)      # 반올림
        self.assertIn("top", cpu.tip)
        self.assertIn("GB", memory.text)
        self.assertIn("1.2%", memory.tip)

    def test_without_the_share_of_the_machine_the_average_stands_in(self):
        cpu = scan_headline.usage_facts(latest(cpu_system_percent_avg=None))[0]
        self.assertIn("640%", cpu.text)
        self.assertNotIn("None", cpu.text + cpu.tip)

    def test_memory_columns_missing_still_gives_the_cpu_part(self):
        row = latest()
        del row["rss_peak_kb"], row["memory_peak_percent"]
        self.assertEqual(len(scan_headline.usage_facts(row)), 1)

    def test_both_languages(self):
        korean = [fact.text for fact in scan_headline.usage_facts(latest())]
        i18n.set_language("en")
        self.assertNotEqual(korean, [fact.text for fact in scan_headline.usage_facts(latest())])


class HeadlineTests(unittest.TestCase):
    def of(self, mine=False, names=None, **fields):
        return scan_headline.of(snapshot(**fields), mine, names or {})

    def test_never_run(self):
        head = self.of(latest_run=None)
        self.assertEqual((head.running, head.kind, head.path, head.percent), (False, "", "", None))
        self.assertEqual(head.text, i18n.t("scan.headline.never"))
        self.assertEqual(head.facts, ())

    def test_waiting_says_how_the_last_one_ended_and_when_it_started(self):
        head = self.of()
        self.assertIn(i18n.t("digest.status.completed"), head.text)
        started = [fact for fact in head.facts if "12-22" in fact.text]
        self.assertEqual(len(started), 1)
        self.assertIn("야간 시간창", started[0].tip, "시간창 설명은 툴팁으로")
        self.assertNotIn("야간 시간창", " ".join(fact.text for fact in head.facts))

    def test_what_is_left_still_shows_while_waiting(self):
        """아침에 멈춘 밤은 다음 밤에 이어서 돈다."""

        head = self.of(accounts=[account(done=30, total=40, pending=10)])
        self.assertIn(i18n.t("scan.pending_tasks", count=10), [fact.text for fact in head.facts])
        self.assertEqual((head.done, head.total), (30, 40))

    def test_running_names_the_kind_the_percent_and_the_place(self):
        row = latest(status="running", triggered_by="daytime", current_path="/x/top7", current_account_id="a")
        head = self.of(is_running=True, latest_run=row, accounts=[account(done=10, total=40)], names={"a": "alpha"})
        self.assertTrue(head.running)
        self.assertEqual(head.kind, "daytime")
        self.assertIn(i18n.t("scan.kind.daytime"), head.text)
        self.assertEqual(head.path, "/x/top7")
        self.assertIn("alpha", head.current)
        self.assertIn("25%", head.text)

    def test_a_scan_this_window_started_counts_before_its_row_appears(self):
        head = self.of(mine=True)
        self.assertEqual((head.running, head.kind), (True, "gui"))

    def test_every_fact_is_short(self):
        row = latest(status="running")
        for language in ("ko", "en"):
            i18n.set_language(language)
            self.addCleanup(i18n.set_language, "ko")
            head = self.of(is_running=True, latest_run=row, accounts=[account(done=1234, total=45678, pending=44444)])
            self.assertEqual(len(head.facts), 5)
            for fact in head.facts:
                self.assertLessEqual(len(fact.text), 46, fact.text)


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class StatusCardTests(_GuiCase):
    def setUp(self):
        super().setUp()
        from smvwp.gui.scan_tab import ScanTab

        self.tab = ScanTab(self.data_dir, lambda: self.config)
        self.addCleanup(self.tab.shutdown)
        self.tab.retranslate()
        self.tab.resize(1300, 900)
        self.tab.show()
        self.tab._on_scan_status_ready(snapshot(accounts=[]))
        _app().processEvents()

    def labels(self):
        from smvwp.qt.QtWidgets import QLabel

        return [label.text() for label in self.tab.status_card.findChildren(QLabel) if label.isVisible() and label.text()]

    def test_no_sentence_about_cores_stands_in_the_card(self):
        shown = self.labels()
        self.assertTrue(shown)
        self.assertEqual([text for text in shown if "코어 1개" in text or "|" in text], [])
        self.assertIn(i18n.t("scan.fact.cpu", system="20"), shown)

    def test_the_chips_give_way_before_the_window_does(self):
        """알약 줄이 창의 최소 폭을 키우면 좁은 창에서 단추가 밀려 나간다."""

        card = self.tab.status_card
        before = card.minimumSizeHint().width()
        card.facts.set_chips([("가나다라마바사아자차카타파하" * 3, "soft", "")] * 6)
        self.assertEqual(card.minimumSizeHint().width(), before)

    def test_the_same_chips_are_used_again(self):
        """몇 초마다 부른다 - 위젯을 새로 지으면 깜빡이고 쌓인다."""

        row = self.tab.status_card.facts
        first = list(row.chips)
        self.tab._on_scan_status_ready(snapshot())
        self.assertTrue(first)
        self.assertTrue(all(a is b for a, b in zip(first, row.chips)))

    def test_an_error_stands_in_the_same_place_and_leaves_with_the_next_read(self):
        card = self.tab.status_card
        self.tab._on_scan_status_failed("boom")
        self.assertIn("boom", card.note.text())
        self.assertTrue(card.note.isVisibleTo(card))
        self.tab._on_scan_status_ready(snapshot())
        self.assertFalse(card.note.isVisibleTo(card))

    def test_a_view_only_window_keeps_saying_why_after_a_language_change(self):
        self.tab.set_view_only(True)
        self.assertEqual(self.tab.status_card.run_btn.toolTip(), i18n.t("scan.view_only_tip"))
        self.tab.retranslate()
        self.assertEqual(self.tab.status_card.run_btn.toolTip(), i18n.t("scan.view_only_tip"))
        self.assertEqual(self.tab.status_card.progress_btn.toolTip(), i18n.t("scan.btn.progress_tooltip"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
