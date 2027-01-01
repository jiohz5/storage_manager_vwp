"""상세 스캔 › 요약 · 계정별 - 글 대신 그림 (2026-12-05).

요약은 카드 넷이 글자뿐이었고 살펴볼 것은 같은 회색 문장이 줄줄이였다. 계정별은 흰
바탕 표 하나였다. 사용자: "요약, 계정별, 용량 변화 메뉴가 밋밋함. 시각적 요소 강화".

- 요약: 카드마다 아이콘 칸과 물든 색(상태를 따라), 알약. 살펴볼 것은 줄마다 종류 알약 ·
  계정 · 오른쪽 값 · 아래 설명 (`visuals.ActionDelegate`). 옆에 계정별 증감 막대
  (`visuals.ChangeList`) - 누르면 그 계정의 용량 변화.
- 계정별: 표 위에 요약 띠 (진행률 · 계정마다 찾은 용량 몫 · 실패 알약), 진행 칸과 찾은 용량
  칸에 막대, 성격과 비고는 알약.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from smvwp import scan_digest
from tests.support import round_of
from tests.test_gui_smoke import _app, _GuiCase

GB = 1024 * 1024


def _finding(kind, account="cae_sim", urgent=False, **kwargs):
    values = dict(kind=kind, account=account, account_id=f"id_{account}", path="", size_kb=None,
                  delta_kb=None, count=0, urgent=urgent)
    values.update(kwargs)
    return scan_digest.Finding(**values)


def _digest(findings=(), growth=(), status="completed"):
    digest = scan_digest.Digest(
        scanned_at="2026-12-04T15:10:00+00:00", run_status=status, run_seconds=7 * 3600,
    )
    digest.findings = list(findings)
    digest.growth = [scan_digest.AccountGrowth(f"id_{name}", name, total, delta)
                     for name, total, delta in growth]
    compared = [item for item in digest.growth if item.delta_kb is not None]
    digest.accounts_total = len(digest.growth)
    digest.accounts_compared = len(compared)
    digest.total_delta_kb = sum(item.delta_kb for item in compared) if compared else None
    return digest


class SummaryVisualTests(unittest.TestCase):
    def setUp(self):
        _app()
        from smvwp.gui.summary_page import SummaryPage

        self.page = SummaryPage()
        self.page.resize(1200, 700)

    def rows(self):
        listing = self.page.findings_list
        return [listing.item(row) for row in range(listing.count())]

    def test_findings_are_drawn_as_cards_with_a_kind_chip(self):
        from smvwp.gui.visuals import ActionDelegate

        self.page.show_digest(_digest(findings=[
            _finding(scan_digest.FINDING_FAILED, account="pd_top", urgent=True, count=2),
            _finding(scan_digest.FINDING_LARGE_FILE, path="/a/b/tran.tr0", size_kb=40 * GB, delta_kb=None),
            _finding(scan_digest.FINDING_GROWTH, size_kb=620 * GB, delta_kb=41 * GB),
        ]))
        self.assertIsInstance(self.page.findings_list.itemDelegate(), ActionDelegate)
        cards = [item.data(ActionDelegate.CARD_ROLE) for item in self.rows()]
        self.assertTrue(all(cards))
        failed, large, growth = cards
        self.assertEqual(failed["title"], "pd_top")
        self.assertEqual(failed["level"], 1)           # 급한 것은 주황 띠
        self.assertEqual(failed["chip"][1], "tier_emergency")
        self.assertIn("2", failed["metric"])
        self.assertEqual(large["chip"][1], "done")
        self.assertIn("40", large["metric"])
        self.assertEqual(growth["metric"][0], "+")
        self.assertTrue(growth["metric_change"])
        self.assertNotEqual(large["level"], 1)
        # 설명 줄에는 계정 이름을 되풀이하지 않는다 (제목에 있다).
        self.assertFalse(failed["detail"].startswith("pd_top"))
        # 칸의 글자는 예전 문장 그대로 - 툴팁·시험이 읽는다.
        self.assertTrue(self.rows()[0].text().startswith("pd_top"))

    def test_one_account_puts_the_place_first(self):
        """계정 하나를 골랐으면 계정 이름은 되풀이다 - 제목은 그 자리, 둘째 줄은 까닭, 크기는 오른쪽 한 번."""

        from smvwp.gui.visuals import ActionDelegate

        digest = _digest(findings=[
            _finding(scan_digest.FINDING_LARGE_FILE, path="/a/01_run_x/out/tran.tr0", size_kb=40 * GB),
            _finding(scan_digest.FINDING_COLD, path="/a/scratch/old", size_kb=3 * GB, when=1700000000, count=180),
            _finding(scan_digest.FINDING_GROWTH, size_kb=620 * GB, delta_kb=41 * GB),
            _finding(scan_digest.FINDING_FAILED, count=2),
        ])
        digest.account_id = "id_cae_sim"
        self.page.show_digest(digest)
        cards = [item.data(ActionDelegate.CARD_ROLE) for item in self.rows()]
        self.assertEqual([card["title"] for card in cards],
                         ["01_run_x … tran.tr0", "scratch/old", "지난 스캔보다 늘었습니다", "재지 못한 경로 2곳"])
        for card in cards[:2]:
            self.assertNotIn(card["metric"], card["detail"])
        self.assertEqual(cards[3]["metric"], "")
        self.assertTrue(all("cae_sim" in item.text() for item in self.rows()), "툴팁과 목록 글은 온 문장 그대로")
        self.assertEqual(self.page.card_findings.detail.text(), "급한 것은 없습니다")

    def test_every_kind_has_its_own_chip(self):
        kinds = (scan_digest.FINDING_FAILED, scan_digest.FINDING_PARTIAL, scan_digest.FINDING_LARGE_FILE,
                 scan_digest.FINDING_GROWTH, scan_digest.FINDING_COLD, scan_digest.FINDING_UNAVAILABLE)
        from smvwp.gui.visuals import ActionDelegate

        findings = []
        for kind in kinds:
            extra = {}
            if kind in (scan_digest.FINDING_LARGE_FILE, scan_digest.FINDING_COLD):
                extra = dict(path="/a/x.bin", size_kb=GB, when=1700000000, count=400)
            if kind == scan_digest.FINDING_GROWTH:
                extra = dict(size_kb=GB, delta_kb=GB)
            if kind == scan_digest.FINDING_UNAVAILABLE:
                extra = dict(reason="unreadable", detail="EACCES", when="2026-12-04T15:10:00+00:00")
            findings.append(_finding(kind, **extra))
        self.page.show_digest(_digest(findings=findings))
        chips = [item.data(ActionDelegate.CARD_ROLE)["chip"][0] for item in self.rows()]
        self.assertEqual(len(set(chips)), len(kinds), chips)
        for chip in chips:
            self.assertNotIn("digest.", chip)

    def test_nothing_found_is_one_quiet_line_not_a_card(self):
        from smvwp.gui.visuals import ActionDelegate

        self.page.show_digest(_digest())
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0].data(ActionDelegate.CARD_ROLE))

    def test_account_changes_stand_beside_the_findings_as_bars(self):
        from smvwp.gui.page_parts import TAB_GROWTH

        self.page.show_digest(_digest(growth=[
            ("eda_pnr", 1210 * GB, 133 * GB), ("cae_sim", 620 * GB, 41 * GB),
            ("pd_top", 410 * GB, -8 * GB), ("new_one", 10 * GB, None),
        ]))
        rows = self.page.growth_list.rows()
        # 견준 계정만, 많이 는 순.
        self.assertEqual([row[1] for row in rows], ["eda_pnr", "cae_sim", "pd_top"])
        self.assertEqual(rows[2][2], -8 * GB)
        self.assertTrue(self.page.growth_list.isVisibleTo(self.page))
        self.assertFalse(self.page.growth_empty.isVisibleTo(self.page))
        chosen = []
        self.page.finding_chosen.connect(lambda account, tab: chosen.append((account, tab)))
        self.page.growth_list.chosen.emit("id_cae_sim")
        self.assertEqual(chosen, [("id_cae_sim", TAB_GROWTH)])

    def test_without_a_comparison_the_bars_give_way_to_a_line(self):
        self.page.show_digest(_digest(growth=[("cae_sim", 620 * GB, None)]))
        self.assertFalse(self.page.growth_list.isVisibleTo(self.page))
        self.assertTrue(self.page.growth_empty.isVisibleTo(self.page))
        self.assertTrue(self.page.growth_empty.text())

    def test_cards_carry_an_icon_and_a_colour_that_follows_the_state(self):
        for card in (self.page.card_run, self.page.card_delta, self.page.card_biggest,
                     self.page.card_findings):
            self.assertIsNotNone(card.icon_tile)
        self.page.show_digest(_digest())
        self.assertEqual(self.page.card_run.property("hue"), "tier_normal")
        self.assertEqual(self.page.card_findings.property("hue"), "tier_normal")
        self.page.show_digest(_digest(status="error", findings=[
            _finding(scan_digest.FINDING_FAILED, urgent=True, count=1)]))
        self.assertEqual(self.page.card_run.property("hue"), "tier_alert")
        self.assertEqual(self.page.card_findings.property("hue"), "tier_alert")
        self.page.show_digest(_digest(findings=[
            _finding(scan_digest.FINDING_LARGE_FILE, path="/a/b", size_kb=GB)]))
        self.assertEqual(self.page.card_findings.property("hue"), "tier_warn")

    def test_the_delta_card_counts_grown_and_shrunk_accounts(self):
        self.page.show_digest(_digest(growth=[
            ("a", 10 * GB, 3 * GB), ("b", 10 * GB, 1 * GB), ("c", 10 * GB, -2 * GB), ("d", 10 * GB, 0),
        ]))
        chips = self.page.card_delta.chip_texts()
        self.assertEqual(len(chips), 2, chips)
        self.assertIn("2", chips[0])
        self.assertIn("1", chips[1])

    def test_the_findings_card_counts_each_kind(self):
        self.page.show_digest(_digest(findings=[
            _finding(scan_digest.FINDING_FAILED, urgent=True, count=1),
            _finding(scan_digest.FINDING_LARGE_FILE, path="/a/b", size_kb=GB),
            _finding(scan_digest.FINDING_LARGE_FILE, path="/a/c", size_kb=GB),
        ]))
        chips = self.page.card_findings.chip_texts()
        self.assertEqual(len(chips), 2, chips)
        self.assertTrue(any("2" in chip for chip in chips), chips)

    def test_the_run_card_shows_its_status_as_a_chip(self):
        self.page.show_digest(_digest(status="paused"))
        self.assertEqual(len(self.page.card_run.chip_texts()), 1)
        self.assertNotIn("digest.", self.page.card_run.chip_texts()[0])


def _entry(account_id, measured_gb, done=900, total=1000, failed=0, partial=0, pending=0):
    return SimpleNamespace(
        account_id=account_id, baseline_done=done, baseline_total=total,
        pending_baseline_count=pending, measured_kb=measured_gb * GB, eta_seconds=None,
        current_scan_at="2026-12-04T15:10:00+00:00", last_completed_generation=3,
        failed_count=failed, partial_paths=["/x"] * partial,
    )


def _account(account_id, name, kind="project"):
    return SimpleNamespace(account_id=account_id, name=name, path=f"/data/{name}", kind=kind)


class AccountsVisualTests(unittest.TestCase):
    def setUp(self):
        _app()
        from smvwp.gui.accounts_page import AccountsPage

        self.page = AccountsPage()
        self.page.resize(1200, 700)
        self.accounts = [_account("a", "eda_pnr"), _account("b", "pd_top", "backup"),
                         _account("c", "rf_lib", "unset")]
        snapshot = SimpleNamespace(accounts=[
            _entry("a", 1200), _entry("b", 400, done=250, total=1000, failed=2, pending=40),
            _entry("c", 100, done=0, total=0),
        ])
        self.page.show_accounts(snapshot, self.accounts, False, round_of(
            ("a", "doing", 900, 1000), ("b", "doing", 250, 1000), ("c", "waiting", 0, 1000)))

    def test_a_band_above_the_table_shows_how_far_the_round_got(self):
        """띠는 이번 바퀴의 진행 (디렉터리) - 계정들의 크기를 더하지 않는다 (2026-12-21)."""

        band = self.page.band
        self.assertTrue(band.isVisibleTo(self.page))
        self.assertEqual(band.value.text(), "38%")       # 1,150 / 3,000 - 아직 차례가 안 온 계정도 이번 바퀴다
        self.assertNotIn("TB", band.value.text() + band.sub.text())
        parts = self.page.share.parts()
        self.assertEqual([part[0] for part in parts], [900, 250])   # 계정 순서 그대로, 끝낸 디렉터리 (0 은 빠짐)
        self.assertEqual(len({part[1] for part in parts}), 2)   # 계정마다 다른 색
        self.assertIn("900/1,000", parts[0][2])
        self.assertIn("1,150/3,000", band.sub.text())

    def test_places_not_read_are_a_chip_on_the_band(self):
        self.assertEqual(self.page.band.chip_texts(), ["못 읽은 곳이 있는 계정 1"])

    def test_a_finished_round_says_so_like_home_does(self):
        """바퀴를 다 돌면 홈은 100% 인데 이 쪽은 모든 칸이 '-' 였다 (2027-01 화면 점검)."""

        from datetime import datetime

        from smvwp.gui.accounts_page import (
            SCAN_ACCT_ETA, SCAN_ACCT_LAST, SCAN_ACCT_MEASURED, SCAN_ACCT_PENDING, SCAN_ACCT_PROGRESS)
        from smvwp.gui.widgets import CellDelegate

        entries = []
        for account_id, size in (("a", 1200), ("b", 400)):
            entry = _entry(account_id, 0, done=0, total=0)
            entry.measured_kb, entry.current_measured_kb = None, size * GB
            entry.last_completed_at = "2027-01-04T15:14:00+00:00"
            entries.append(entry)
        self.page.show_accounts(SimpleNamespace(accounts=entries), self.accounts[:2], False, round_of(
            ("a", "done", 900, 900), ("b", "done", 12, 12), next_start=datetime(2027, 1, 5, 22)))
        table = self.page.table
        for row in range(2):
            cell = table.item(row, SCAN_ACCT_PROGRESS)
            self.assertEqual((cell.text(), cell.data(CellDelegate.BAR_ROLE)), ("100%", (1.0, "good")))
            self.assertIn("끝냈습니다", cell.toolTip())
            self.assertNotEqual(table.item(row, SCAN_ACCT_LAST).text(), "-")
        self.assertEqual(table.item(0, SCAN_ACCT_MEASURED).text(), "1.2 TB")
        self.assertTrue(table.isColumnHidden(SCAN_ACCT_PENDING) and table.isColumnHidden(SCAN_ACCT_ETA),
                        "줄마다 '-' 뿐인 칸은 세우지 않는다")
        self.assertEqual(self.page.band.value.text(), "100%")
        self.assertEqual(self.page.band.chip_texts(), ["다음 바퀴 오늘 밤 22:00"])

    def test_progress_and_measured_cells_carry_bars(self):
        from smvwp.gui.accounts_page import SCAN_ACCT_MEASURED, SCAN_ACCT_PROGRESS
        from smvwp.gui.widgets import CellDelegate

        table = self.page.table
        progress = table.item(1, SCAN_ACCT_PROGRESS)
        self.assertAlmostEqual(progress.data(CellDelegate.BAR_ROLE)[0], 0.25)
        # 칸에는 막대와 % 만 - 완료/전체는 툴팁 (가장 작은 창에서도 표가 옆으로 밀리지 않게).
        self.assertEqual(progress.text(), "25%")
        self.assertIn("250/1,000", progress.toolTip())
        waiting = table.item(2, SCAN_ACCT_PROGRESS)
        self.assertIsNone(waiting.data(CellDelegate.BAR_ROLE))
        self.assertEqual(waiting.data(CellDelegate.CHIP_ROLE)[0], "대기")
        measured = [table.item(row, SCAN_ACCT_MEASURED).data(CellDelegate.BAR_ROLE) for row in range(3)]
        self.assertEqual(measured[0][0], 1.0)
        self.assertAlmostEqual(measured[1][0], 400 / 1200)
        self.assertIsNone(measured[2], "차례가 안 온 계정은 끝낸 스캔의 합계 - 아직 없다")
        self.assertIsInstance(table.itemDelegate(), CellDelegate)

    def test_a_few_accounts_do_not_leave_a_white_field(self):
        """계정이 셋이면 표도 세 줄 높이다 - 남는 세로는 바탕 (용량 변화 표와 같이)."""

        self.assertLess(self.page.table.maximumHeight(), 400)

    def test_an_account_whose_path_was_not_seen_says_why(self):
        from smvwp.gui.accounts_page import SCAN_ACCT_PROGRESS
        from smvwp.gui.widgets import CellDelegate

        self.page.show_accounts(SimpleNamespace(accounts=[_entry("a", 0, done=0, total=0)]), self.accounts[:1], False,
                                round_of(("a", "unseen", 0, 0)))
        cell = self.page.table.item(0, SCAN_ACCT_PROGRESS)
        self.assertEqual(cell.data(CellDelegate.CHIP_ROLE)[1], "tier_alert")
        self.assertTrue(cell.toolTip())
        self.assertEqual(self.page.band.value.text(), "-")

    def test_kind_and_note_are_chips(self):
        from smvwp.gui.accounts_page import SCAN_ACCT_KIND, SCAN_ACCT_NOTE
        from smvwp.gui.widgets import CellDelegate

        table = self.page.table
        kinds = [table.item(row, SCAN_ACCT_KIND).data(CellDelegate.CHIP_ROLE) for row in range(3)]
        self.assertTrue(all(kinds))
        self.assertEqual(len({kind[1] for kind in kinds}), 3)
        self.assertEqual(kinds[0][0], table.item(0, SCAN_ACCT_KIND).text())
        note = table.item(1, SCAN_ACCT_NOTE).data(CellDelegate.CHIP_ROLE)
        self.assertEqual(note[1], "tier_warn")
        self.assertIn("2", note[0])
        self.assertFalse(table.item(0, SCAN_ACCT_NOTE).data(CellDelegate.CHIP_ROLE))


class AccountsBandLookTests(unittest.TestCase):
    def test_the_accounts_band_has_an_icon_and_colour(self):
        _app()
        from smvwp.gui.accounts_page import AccountsPage

        page = AccountsPage()
        self.assertIsNotNone(page.band.icon_tile)
        self.assertEqual(page.band.property("hue"), "scan")


class GrowthBandTests(_GuiCase):
    """용량 변화 띠 - 큰 값과 전후 막대뿐이었다. 아이콘 칸 · 색, 는 경로 · 준 경로 알약."""

    def setUp(self):
        super().setUp()
        from smvwp.gui.growth_page import GrowthPage

        self.page = GrowthPage()
        self.page.retranslate()
        self.addCleanup(self.page.close)
        self.account = self.config.accounts[0]

    def snapshot(self, growth):
        from smvwp.nightly_scan import AccountScanSnapshot, StatusSnapshot

        entry = AccountScanSnapshot(
            account_id=self.account.account_id, account_name=self.account.name,
            last_completed_generation=3, top_paths=[], growth=list(growth),
            pending_baseline_count=0, current_scan_at="2026-10-01T00:00:00+00:00",
            previous_scan_at="2026-09-30T00:00:00+00:00",
            current_measured_kb=700 * GB, previous_measured_kb=500 * GB, measured_delta_kb=200 * GB,
        )
        return StatusSnapshot(is_running=False, window_description="", latest_run=None, accounts=[entry])

    def test_the_band_counts_grown_and_shrunk_paths(self):
        from smvwp import i18n

        i18n.set_language("ko")
        root = self.account.path
        self.page.show_account(self.snapshot([
            {"path": f"{root}/small", "current_kb": 100 * GB, "previous_kb": 90 * GB},
            {"path": f"{root}/big", "current_kb": 500 * GB, "previous_kb": 100 * GB},
            {"path": f"{root}/new", "current_kb": 50 * GB, "previous_kb": None},
            {"path": f"{root}/lib", "current_kb": 50 * GB, "previous_kb": 100 * GB},
            {"path": f"{root}/same", "current_kb": 50 * GB, "previous_kb": 50 * GB},
        ]), self.account)
        chips = self.page.band.chip_texts()
        self.assertIn(i18n.t("scan.band.grown", count=3), chips)
        self.assertIn(i18n.t("scan.band.shrunk", count=1), chips)

    def test_the_band_has_an_icon_and_colour(self):
        self.assertIsNotNone(self.page.band.icon_tile)
        self.assertEqual(self.page.band.property("hue"), "report")


class ChipOnlyCellWidthTests(unittest.TestCase):
    """알약이 칸의 말 전부면 알약만 그린다 - 폭도 알약 몫만 잡는다. 글자 몫과 알약 몫을 둘 다
    잡아 계정별 표의 성격 칸이 두 배로 넓었고, 가장 작은 창에서 표가 옆으로 밀렸다."""

    def test_a_chip_only_cell_is_as_wide_as_its_chip(self):
        _app()
        from smvwp.qt.QtWidgets import QStyleOptionViewItem, QTableWidgetItem

        from smvwp.gui.widgets import CellDelegate, read_only_table

        table = read_only_table(2)
        table.setRowCount(1)
        delegate = CellDelegate(table)
        only = QTableWidgetItem("데이터 백업")
        only.setData(CellDelegate.CHIP_ROLE, ("데이터 백업", "change_up"))
        plain = QTableWidgetItem("데이터 백업")
        table.setItem(0, 0, only)
        table.setItem(0, 1, plain)
        option = QStyleOptionViewItem()
        option.font = table.font()
        chip_width = delegate.sizeHint(option, table.model().index(0, 0)).width()
        text_width = delegate.sizeHint(option, table.model().index(0, 1)).width()
        self.assertLess(chip_width, text_width + 40)


class BarColourTests(unittest.TestCase):
    def test_section_hues_are_bar_colours(self):
        from smvwp.gui import theme
        from smvwp.gui.widgets import bar_color

        for name, value in theme.HUES.items():
            self.assertEqual(bar_color(name), value[0])


if __name__ == "__main__":
    unittest.main()
