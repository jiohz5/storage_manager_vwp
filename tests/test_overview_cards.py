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
        self.assertEqual(list(cards), ["pass", "hours", "night", "daily", "plan", "schedule", "accounts", "runs"])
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


def _story(running: bool = True):
    from smvwp import night_story

    now = datetime(2026, 12, 3, 1, 12)
    start = now - timedelta(hours=3, minutes=12)

    def block(account_id, name, share, phase, started, ended, outcome, done=None, left=None):
        return night_story.Block(account_id=account_id, name=name, share=share, reason="age", deferred=False,
                                 phase=phase, lane=0, volume="v1", status="", started=started, ended=ended,
                                 done_dirs=done, failed_dirs=0, partial_dirs=0, left_dirs=left, outcome=outcome)

    return night_story.Story(
        run_id="r1", mode=night_story.MODE_NIGHT, status="running" if running else "completed",
        started=start, ended=None if running else now, parallel=2, now=now, blocks=[
            block("a7", "acct7", "backup", 1, None, None, night_story.OUT_NOT_REACHED),
            block("a4", "acct4", "project", 0, start + timedelta(hours=1), None, night_story.OUT_RUNNING, 1200, 300),
            block("a0", "acct0", "project", 0, start, start + timedelta(minutes=55), night_story.OUT_DONE, 4321),
        ])


class NightByAccountTests(unittest.TestCase):
    """2026-12-17 사용자 "현황에 잘 안 보여, 어떤 계정이 이 밤에 얼마나 돌았는지인데"."""

    def setUp(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui.overview_page import OverviewPage

        self.page = OverviewPage()
        self.page.resize(1200, 900)
        self.page.show_overview(_overview(), _Settings())

    def tearDown(self):
        self.page.deleteLater()

    def cell(self, row, column):
        from smvwp.gui.overview_page import Chip

        table = self.page.night_table
        item = table.item(row, column)
        if item is not None:
            return item.text()
        widget = table.cellWidget(row, column)
        chips = widget.findChildren(Chip) if widget is not None else []
        return chips[0].text() if chips else ""

    def test_each_account_is_a_row_with_its_share_time_and_folders(self):
        from smvwp.gui import overview_page as module

        self.page.show_night(_story())
        table = self.page.night_table
        self.assertEqual(self.page.night_title.text(), "지금 도는 실행 - 계정마다")
        self.assertEqual([self.cell(row, module.N_ACCOUNT) for row in range(3)], ["acct0", "acct4", "acct7"],
                         "시작한 차례대로, 차례만 있던 것은 아래")
        self.assertEqual(self.cell(0, module.N_SHARE), "프로젝트")
        self.assertEqual(self.cell(0, module.N_SPAN), "22:00 → 22:55")
        self.assertEqual(self.cell(0, module.N_TOOK), "55분")
        self.assertEqual(self.cell(0, module.N_DIRS), "4,321")
        self.assertEqual(self.cell(0, module.N_RESULT), "그 바퀴를 끝냄")
        self.assertEqual(self.cell(1, module.N_TOOK), "2시간 12분", "도는 중이면 지금까지")
        self.assertEqual(self.cell(1, module.N_DIRS), "1,200 · 남은 300")
        self.assertEqual(self.cell(2, module.N_SHARE), "백업")
        self.assertEqual(self.cell(2, module.N_SPAN), "-")
        self.assertIsNotNone(table.cellWidget(1, module.N_PASS), "이 바퀴 막대 - 현황의 계정 진행")
        self.assertFalse(table.isHidden())

    def test_a_finished_night_names_when_and_the_chosen_account_is_marked(self):
        from smvwp.gui import overview_page as module

        self.page.show_night(_story(running=False), "a4")
        self.assertEqual(self.page.night_title.text(), "지난밤 - 계정마다")
        self.assertIn("22:00 → 01:12", self.page.night_when.text())
        table = self.page.night_table
        self.assertEqual([index.row() for index in table.selectionModel().selectedRows()], [1])
        picked = []
        self.page.account_selected.connect(picked.append)
        self.page.mark_account("a0")
        self.assertEqual(picked, [], "짚기는 신호를 내지 않는다 (위 계정 고르기와 맞물려 돌지 않게)")
        self.assertEqual([index.row() for index in table.selectionModel().selectedRows()], [0])
        opened = []
        self.page.account_opened.connect(opened.append)
        table.cellDoubleClicked.emit(2, module.N_ACCOUNT)
        self.assertEqual(opened, ["a7"])

    def test_without_a_run_it_says_so(self):
        self.page.show_night(None)
        self.assertTrue(self.page.night_table.isHidden())
        self.assertIn("아직 실행 기록이 없습니다", self.page.night_empty.text())


class _NightSettings(_Settings):
    nightly_parallel_accounts = 8
    night_volume_accounts = 2
    checkpoint_workers = 8
    daytime_scan = False
    daytime_parallel_volumes = 1
    daytime_walk_workers = 2


def _daily_config(hours, backups=(), **settings):
    """계정마다 한 바퀴 시간 `{이름: 시간}` - 모두 다른 볼륨 (`/v이름/이름`). `backups` 의 이름은 백업."""

    from types import SimpleNamespace

    accounts = [SimpleNamespace(account_id=f"a{index}", name=f"acct{index}", path=f"/v{index}/acct{index}",
                                enabled=True, kind_is_backup=f"acct{index}" in backups,
                                kind_is_project=f"acct{index}" not in backups,
                                # 백업 계정은 담기는 위치 아래만 잰다 (판 .18.3) - 없으면 재지도 세지도 않는다
                                backup_roots=[f"/v{index}/acct{index}/in"])
                for index in range(9)]
    overview = _overview()
    for item in overview.accounts:
        item.full_seconds = hours.get(item.name, 1) * 3600.0
    night = _NightSettings()
    for key, value in settings.items():
        setattr(night, key, value)
    return overview, SimpleNamespace(accounts=accounts, settings=night)


class DailyCardTests(unittest.TestCase):
    """'하루 한 바퀴 되나' 카드 (2026-12-16 사용자 "꼭 하루 한 바퀴 돌릴 수 있는지 안 되는지")."""

    def setUp(self):
        _app()
        i18n.set_language("ko")
        from unittest.mock import patch
        from pathlib import Path

        from smvwp import nightly_scan
        from smvwp.gui.overview_page import OverviewPage

        patcher = patch.object(nightly_scan.paths, "volume_key",
                               side_effect=lambda path, source=None: Path(path).parts[1])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.page = OverviewPage()
        self.page.resize(1200, 900)

    def tearDown(self):
        self.page.deleteLater()

    def chips(self, row):
        from smvwp.gui.overview_widgets import Chip

        items = [row.itemAt(index).widget() for index in range(row.count())]
        return [item.text() for item in items if isinstance(item, Chip)]

    def test_without_the_accounts_there_is_no_card(self):
        self.page.show_overview(_overview(), _Settings())
        self.assertTrue(self.page.cards["daily"].isHidden())

    def test_a_night_that_fits_says_so_and_asks_nothing(self):
        overview, config = _daily_config({"acct1": 3})
        self.page.show_overview(overview, config.settings, config)
        self.assertFalse(self.page.cards["daily"].isHidden())
        self.assertIn("밤만으로 됨", self.page.daily_verdict.text())
        self.assertEqual(self.page.daily_verdict.kind, "tier_normal")
        self.assertEqual(self.chips(self.page.daily_levers), [])
        facts = self.chips(self.page.daily_facts)
        self.assertIn("밤 8시간 · 갈래 8", facts)
        self.assertIn("낮 스캔 안 함", facts)
        self.assertEqual(self.page.project_label.text(), "프로젝트 · 밤")
        self.assertEqual(self.page.project_text.text(), "밤 8시간에 3시간")
        self.assertEqual(self.page.backup_text.text(), "백업 계정 없음")

    def test_a_short_night_names_what_to_raise_for_projects(self):
        overview, config = _daily_config({"acct1": 20})
        self.page.show_overview(overview, config.settings, config)
        self.assertIn("프로젝트가 밤에 안 끝남", self.page.daily_verdict.text())
        self.assertEqual(self.page.daily_verdict.kind, "tier_alert")
        levers = self.chips(self.page.daily_levers)
        self.assertEqual(levers, ["계정 안 스레드 8 → 16"])
        lead = self.page.daily_levers.itemAt(0).widget()
        self.assertEqual(lead.text(), "프로젝트가 밤에 끝나려면")
        self.assertIn("가장 긴 갈래 20시간", self.chips(self.page.daily_facts))

    def test_projects_at_night_and_backups_by_day_draw_two_bars(self):
        """2026-12-17 "백업은 낮 동안 천천히, 밤엔 프로젝트 한 바퀴 다 나오면 그때 백업" - 막대가 몫마다."""

        overview, config = _daily_config({"acct1": 6, "acct2": 9}, backups=("acct2",), daytime_scan=True,
                                          daytime_walk_workers=8)
        self.page.show_overview(overview, config.settings, config)
        self.assertEqual(self.page.daily_verdict.text(), "밤 프로젝트 · 낮 백업으로 됨")
        # 2026-12-18 (판 .18.3) "평일 밤이건 주말이건 프로젝트 계정들 위주로" - 백업은 평일 낮만
        self.assertEqual(self.page.backup_label.text(), "백업 · 평일 낮")
        self.assertRegex(self.page.backup_text.text(), r"하루에 한 바퀴의 \d+%")
        self.assertEqual(len(self.page.backup_bar.parts), 2)
        self.assertEqual(self.page.backup_bar.parts[0][0], 0.0, "남은 밤 몫은 없다")
        self.assertIn("평일 낮에만", self.page.backup_bar.toolTip())
        self.assertNotIn("남은 밤", self.page.backup_bar.toolTip())
        self.assertEqual(self.chips(self.page.daily_levers), [])

    def test_with_the_daytime_scan_off_the_backup_bar_keeps_the_left_night(self):
        overview, config = _daily_config({"acct1": 2, "acct2": 4}, backups=("acct2",))
        self.page.show_overview(overview, config.settings, config)
        self.assertEqual(self.page.backup_label.text(), "백업 · 남은 밤 + 낮")
        self.assertIn("남은 밤", self.page.backup_bar.toolTip())

    def test_the_bar_stops_before_the_full_pass_line_when_short(self):
        from smvwp.gui.overview_widgets import FitBar

        bar = FitBar()
        bar.resize(500, FitBar.HEIGHT)
        bar.set_parts([(0.4, "#000000")])
        self.assertLess(500 * 0.4 / bar.scale, bar.marker_x())
        bar.set_parts([(1.5, "#000000"), (0.5, "#000000")])
        self.assertGreater(500 * 2.0 / bar.scale, bar.marker_x())
        self.assertLessEqual(500 * 2.0 / bar.scale, 500)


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
