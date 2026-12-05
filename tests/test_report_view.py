"""보고서 창을 그림으로 (2026-12-05).

보고서 창은 텍스트 파일을 회색 고정폭 상자 하나에 그대로 붓는 것이었다 ("밋밋함"). 이제
보고서 글을 절로 나눠(`report_view.parse`) 절마다 카드 - 계정 사용률 표는 등급 알약과
막대, 나머지 절은 제목과 본문(계정 줄 굵게, 늘어난 양 청록). 위 띠에 언제 만든 보고서인지와
등급별 계정 수(색 막대 · 알약). 원문은 옆 탭에 그대로.

견본을 만들다 보고서 버그 둘도 드러났다:
- 주간 보고서의 용량 변화 제목이 번역 열쇠 그대로 (`[주간 보고서] scan.section_title`).
- 일간 요약 줄이 '가장 급함: ' 뒤가 비었다 (worst="" 를 넘겼다).
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from smvwp import config as config_module
from smvwp import i18n, reports, store, tiers

ROWS = (("dv_regress", 100.0, tiers.FULL), ("eda_pnr", 97.2, tiers.EMERGENCY),
        ("cae_sim", 91.0, tiers.ALERT), ("rf_lib", 42.0, tiers.NORMAL))


class _ReportCase(unittest.TestCase):
    def setUp(self):
        self._language = i18n.get_language()
        i18n.set_language(i18n.KOREAN)
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.tmp.name)
        self.data_dir = root / "data"
        self.config = config_module.load_config(self.data_dir)
        for name, _pct, _tier in ROWS + (("quiet", None, None),):
            path = root / name
            path.mkdir()
            config_module.add_account(self.config, name, str(path), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)
        conn = store.connect(self.data_dir)
        try:
            for account, (name, pct, tier) in zip(self.config.accounts, ROWS):
                store.insert_sample(conn, store.SampleRecord(
                    account_id=account.account_id, collected_at=datetime.now(timezone.utc).isoformat(),
                    ok=True, filesystem=f"nas01:/vol/{name}", byte_pct=pct, byte_tier=tier,
                    inode_pct=12.5, inode_tier=tiers.NORMAL, overall_tier=tier))
        finally:
            conn.close()

    def tearDown(self):
        i18n.set_language(self._language)
        self.tmp.cleanup()


class ReportTextBugTests(_ReportCase):
    def test_the_weekly_change_heading_is_translated(self):
        for language in (i18n.KOREAN, i18n.ENGLISH):
            i18n.set_language(language)
            text = reports.build_weekly_report(self.data_dir, self.config)
            self.assertNotIn("scan.section_title", text)

    def test_the_daily_summary_names_the_most_urgent_account(self):
        text = reports.build_daily_report(self.data_dir, self.config)
        line = next(row for row in text.splitlines() if row.startswith("주의 이상 계정"))
        self.assertIn("dv_regress", line)
        self.assertFalse(line.rstrip().endswith(":"), line)


class ParseTests(_ReportCase):
    def test_the_account_table_becomes_rows(self):
        from smvwp import report_view

        parsed = report_view.parse(reports.build_daily_report(self.data_dir, self.config))
        table = parsed.accounts
        self.assertIsNotNone(table)
        rows = {row.name: row for row in table.rows}
        self.assertEqual(rows["dv_regress"].tier, tiers.FULL)
        self.assertEqual(rows["eda_pnr"].cap_pct, 97.2)
        self.assertEqual(rows["eda_pnr"].inode_pct, 12.5)
        self.assertIsNone(rows["eda_pnr"].quota_pct)
        self.assertEqual(rows["cae_sim"].filesystem, "nas01:/vol/cae_sim")
        # 수집 전 계정은 등급 없이 사유만.
        self.assertIsNone(rows["quiet"].tier)
        self.assertTrue(rows["quiet"].note)
        # 표 아래 요약 줄은 그 절의 끝말.
        self.assertTrue(any("dv_regress" in line for line in table.footer))

    def test_tier_counts_are_most_severe_first(self):
        from smvwp import report_view

        parsed = report_view.parse(reports.build_daily_report(self.data_dir, self.config))
        self.assertEqual(parsed.tier_counts(), [(tiers.FULL, 1), (tiers.EMERGENCY, 1),
                                                (tiers.ALERT, 1), (tiers.NORMAL, 1)])

    def test_title_stamp_and_preamble(self):
        from smvwp import report_view

        parsed = report_view.parse(reports.build_daily_report(self.data_dir, self.config))
        self.assertEqual(parsed.title, i18n.t("reports.daily"))
        self.assertIsNotNone(parsed.stamp)
        self.assertTrue(any("df" in line for line in parsed.preamble))

    def test_bracketed_headings_become_sections(self):
        from smvwp import report_view

        text = "\n".join([
            "Storage Manager VWP - 주간 보고서", "=" * 72, "",
            "[과제 생성]", "-" * 72, "- proj", "    새 과제 2개", "",
            "[주간 보고서] 용량 변화", "", "- eda_pnr (261205 스캔)", "      1.5 GB  +1.5 GB   /a",
        ])
        parsed = report_view.parse(text)
        titles = [section.title for section in parsed.sections]
        self.assertEqual(titles, ["과제 생성", "주간 보고서 · 용량 변화"])
        self.assertEqual(parsed.sections[0].lines, ["- proj", "    새 과제 2개"])
        self.assertIsNone(parsed.accounts)

    def test_lines_without_a_heading_form_an_untitled_section(self):
        from smvwp import report_view

        parsed = report_view.parse(reports.build_cleanup_report(self.data_dir, self.config))
        self.assertEqual(parsed.title, i18n.t("reports.cleanup"))
        self.assertTrue(any("삭제하지 않습니다" in line for line in parsed.preamble))
        self.assertTrue(parsed.sections)
        self.assertEqual(parsed.sections[0].title, "")

    def test_rich_lines_mark_accounts_and_growth(self):
        from smvwp import report_view

        html = report_view.body_html(["- eda_pnr (261205 스캔)", "      1.5 GB  +1.5 GB   /a<b>"],
                                     up_color="#0f766e")
        self.assertIn("<b>", html)
        self.assertIn("#0f766e", html)
        self.assertIn("/a&lt;b&gt;", html)     # 경로의 꺾쇠는 글자 그대로


class DialogTests(_ReportCase):
    def setUp(self):
        super().setUp()
        from tests.test_gui_smoke import _app

        _app()
        reports.generate(self.data_dir, self.config, kinds=[reports.DAILY, reports.WEEKLY])

    def dialog(self):
        from smvwp.gui.reports_dialog import ReportsDialog

        dialog = ReportsDialog(self.data_dir, self.config)
        self.addCleanup(dialog.close)
        return dialog

    def test_each_section_is_a_card(self):
        dialog = self.dialog()
        titles = [card.title.text() for card in dialog.section_cards]
        self.assertEqual(titles[0], i18n.t("reports.view.accounts"))
        self.assertIn("과제 생성", titles)

    def test_the_account_table_has_tier_chips_and_bars(self):
        from smvwp.gui.reports_dialog import ACC_CAP, ACC_TIER
        from smvwp.gui.widgets import CellDelegate

        table = self.dialog().account_table
        names = [table.item(row, 0).text() for row in range(table.rowCount())]
        row = names.index("eda_pnr")
        self.assertEqual(table.item(row, ACC_TIER).data(CellDelegate.CHIP_ROLE),
                         (tiers.label(tiers.EMERGENCY), "tier_emergency"))
        self.assertEqual(table.item(row, ACC_CAP).data(CellDelegate.BAR_ROLE),
                         (0.972, tiers.EMERGENCY))

    def test_the_band_counts_accounts_by_tier(self):
        band = self.dialog().band
        chips = band.chip_texts()
        self.assertIn(f"{tiers.label(tiers.FULL)} 1", chips)
        self.assertIn(f"{tiers.label(tiers.NORMAL)} 1", chips)
        self.assertTrue(band.caption.text())

    def test_the_raw_text_is_still_there(self):
        dialog = self.dialog()
        self.assertIn("dv_regress", dialog.viewer.toPlainText())
        self.assertIn("=" * 72, dialog.viewer.toPlainText())

    def test_switching_kind_loads_that_report(self):
        dialog = self.dialog()
        dialog.kind_buttons[reports.WEEKLY].click()
        self.assertIn(i18n.t("reports.weekly"), dialog.viewer.toPlainText())
        self.assertTrue(any("용량 변화" in card.title.text() for card in dialog.section_cards))

    def test_a_missing_report_says_so(self):
        dialog = self.dialog()
        dialog.kind_buttons[reports.CLEANUP].click()
        self.assertEqual(dialog.viewer.toPlainText(), i18n.t("reports.none"))
        self.assertEqual(dialog.section_cards, [])
        self.assertTrue(dialog.empty_label.isVisibleTo(dialog))

    def test_switching_kind_leaves_no_old_cards_behind(self):
        """지운 카드를 deleteLater 로만 넘기면 이벤트 고리가 돌 때까지 그 자리에 남아, 새 보고서
        카드 뒤에 옛 카드 테두리가 겹쳐 보였다 (일간 -> 주간). 곧바로 숨기고 떼어 낸다."""

        from smvwp.gui.reports_dialog import SectionCard

        dialog = self.dialog()
        dialog.show()
        old = list(dialog.section_cards)
        dialog.kind_buttons[reports.WEEKLY].click()
        # 이벤트 고리를 돌리기 전 - 옛 카드는 이미 떼어져 보이지 않아야 한다.
        holder = dialog.view_scroll.widget()
        self.assertEqual(set(holder.findChildren(SectionCard)), set(dialog.section_cards))
        self.assertFalse(any(card.isVisible() for card in old))

    def test_long_paths_wrap_inside_the_card(self):
        """주간 보고서의 경로는 띄어쓰기 없이 길다 - 카드를 넓히지 않고 칸 안에서 접힌다."""

        deep = "/".join(f"level_{index:02d}_directory" for index in range(14))
        # 창은 날짜 목록의 가장 최근 날 파일을 연다 (6단계).
        weekly = reports.report_days(self.data_dir, reports.WEEKLY, i18n.get_language())[0][1]
        weekly.write_text("\n".join([
            "Storage Manager VWP - 주간 보고서", "=" * 72, "", "[주간 보고서] 용량 변화", "",
            "- eda_pnr (261205 스캔)", f"      1.5 GB  +1.5 GB   /{deep}/tran.tr0", "",
        ]), encoding="utf-8")
        dialog = self.dialog()
        dialog.kind_buttons[reports.WEEKLY].click()
        self.assertLessEqual(dialog.view_scroll.widget().minimumSizeHint().width(), 600)

    def test_the_band_icon_follows_the_kind(self):
        dialog = self.dialog()
        dialog.kind_buttons[reports.WEEKLY].click()
        self.assertEqual(dialog.band.icon_name(), "trend")
        dialog.kind_buttons[reports.CLEANUP].click()
        self.assertEqual(dialog.band.icon_name(), "folder")

    def test_no_translation_keys_leak(self):
        dialog = self.dialog()
        texts = [card.title.text() for card in dialog.section_cards] + dialog.band.chip_texts()
        texts += [dialog.band.caption.text(), dialog.band.value.text(), dialog.band.sub.text()]
        texts += [button.text() for button in dialog.kind_buttons.values()]
        for text in texts:
            self.assertNotIn("reports.", text)


if __name__ == "__main__":
    unittest.main()
