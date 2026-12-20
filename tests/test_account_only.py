"""계정을 가로지르는 통계는 내지 않는다 · 작은 못 읽은 곳은 참고로 (2026-12-21).

사용자 "요약이나 내용 표시해 줄 때 전체 계정에서 몇 % 이런 건 필요 없어 - 내가 등록한 계정이 여러 파트
것의 계정일 수 있어서 이들을 통계 내는 과정이 필요 없다". 그리고 "상세 스캔 요약에서 못 담은 데 -
1GB 미만이면 그냥 참고 차원으로 띄워 주고 상세 보기 하면 이런 게 있었다 정도면 (home 의 . 으로 시작하는
폴더들이었던 것 같다)".
"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import i18n, partial_read, unread
from tests.test_gui_smoke import _app

GB = 1024 * 1024


def _snapshot(name="cae", **kwargs):
    values = dict(account_id=f"id_{name}", account_name=name, unavailable_reason=None, unavailable_detail="",
                  failed_paths=[], partial_details=[], partial_paths=[], failed_count=0, large_files=[],
                  growth=[], cold_folders=[])
    values.update(kwargs)
    return SimpleNamespace(**values)


def _denied(*paths):
    return partial_read.walker_message(
        len(paths), {partial_read.DENIED: len(paths)},
        [(path, partial_read.DENIED, partial_read.KIND_DIR) for path in paths])


# -- 1. 계정을 가로지르는 % 없음 ------------------------------------------------
class PeopleBandTests(unittest.TestCase):
    def setUp(self):
        _app()
        i18n.set_language("ko")
        from smvwp import people
        from smvwp.gui.people_page import PeoplePage

        self.page = PeoplePage()
        self.page.people = [people.Person(name="kim", total_kb=300 * GB), people.Person(name="lee", total_kb=100 * GB)]

    def tearDown(self):
        self.page.deleteLater()

    def test_one_account_says_its_own_share_not_all_accounts(self):
        self.page.scope = "cae_engine"
        self.page._draw_band()
        texts = self.page.band.caption.text() + " " + self.page.band.sub.text()
        self.assertNotIn("모든 계정", texts)
        self.assertIn("75%", self.page.band.sub.text(), "그 계정 안의 몫은 그대로")

    def test_without_an_account_no_percentage_is_made_across_accounts(self):
        self.page.scope = ""
        self.page._draw_band()
        self.assertNotIn("%", self.page.band.sub.text())
        self.assertNotIn("모든 계정", self.page.band.caption.text())

    def test_the_total_column_is_not_called_all_accounts(self):
        self.assertNotIn("모든 계정", i18n.t("people.col.total"))


class AccountsBandTests(unittest.TestCase):
    def test_the_accounts_band_shows_the_pass_not_a_sum_of_their_sizes(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui.scan_pages import AccountsPage

        page = AccountsPage()
        try:
            accounts = [SimpleNamespace(account_id="a", name="pd_top"), SimpleNamespace(account_id="b", name="cae")]
            entry = dict(failed_count=0, partial_paths=[], partial_details=[], pending_baseline_count=0)
            entries = {"a": SimpleNamespace(measured_kb=300 * GB, baseline_done=30, baseline_total=40, **entry),
                       "b": SimpleNamespace(measured_kb=100 * GB, baseline_done=10, baseline_total=60, **entry)}
            parts = []
            with patch.object(page.share, "set_parts", side_effect=lambda got, total: parts.extend(got)):
                page._show_band(entries, accounts)
            self.assertEqual(page.band.value.text() if hasattr(page.band, "value") else "", "40%")
            self.assertNotIn("GB", page.band.sub.text())
            for _size, _hue, tip in parts:
                self.assertNotIn("%", tip, "계정끼리 견준 몫은 없다")
        finally:
            page.deleteLater()


# -- 2. 작은 못 읽은 곳은 참고 --------------------------------------------------
class MinorPlaceTests(unittest.TestCase):
    def test_hidden_places_and_small_folders_are_only_for_reference(self):
        snap = _snapshot(
            failed_paths=[("/proj/cae/secret", "Permission denied"), ("/proj/cae/.cache", "Permission denied")],
            partial_details=[
                ("/proj/cae/users/kim", _denied("/proj/cae/users/kim/.mozilla"), 50 * GB),
                ("/proj/cae/tiny", _denied("/proj/cae/tiny/locked"), 200 * 1024),
                ("/proj/cae/big", _denied("/proj/cae/big/locked"), 50 * GB),
            ])
        places = {place.path: place for place in unread.from_account(snap, "/proj/cae")}
        self.assertFalse(places["/proj/cae/secret"].minor, "맨 위 폴더를 통째로 못 연 것은 알린다")
        self.assertTrue(places["/proj/cae/.cache"].minor, ". 으로 시작하는 숨김 폴더")
        self.assertTrue(places["/proj/cae/users/kim/.mozilla"].minor)
        self.assertTrue(places["/proj/cae/tiny/locked"].minor, "든 폴더가 1GB 미만")
        self.assertEqual(places["/proj/cae/tiny/locked"].folder_kb, 200 * 1024)
        self.assertFalse(places["/proj/cae/big/locked"].minor)

    def test_old_two_part_details_still_read_and_the_entrance_is_never_minor(self):
        snap = _snapshot(unavailable_reason="unreadable", unavailable_detail="Permission denied",
                         partial_details=[("/proj/cae/run", _denied("/proj/cae/run/locked"))])
        places = unread.from_account(snap, "/proj/cae")
        self.assertFalse(places[0].minor)
        self.assertIsNone(places[1].folder_kb)
        self.assertFalse(places[1].minor)

    def test_collect_keeps_to_the_accounts_asked_for(self):
        snapshot = SimpleNamespace(accounts=[
            _snapshot("a", failed_paths=[("/a/x", "Permission denied")]),
            _snapshot("b", failed_paths=[("/b/y", "Permission denied")]),
        ])
        self.assertEqual([place.account for place in unread.collect(snapshot, {"id_a": "/a"})], ["a"])


class DigestTests(unittest.TestCase):
    def test_an_account_missing_only_small_places_gets_a_quiet_note_at_the_end(self):
        from smvwp import scan_digest

        quiet = _snapshot("home", partial_paths=["/h/kim"],
                          partial_details=[("/h/kim", _denied("/h/kim/.cache"), 2 * GB)])
        findings = scan_digest._findings([quiet], None)
        partial = [item for item in findings if item.kind == scan_digest.FINDING_PARTIAL]
        self.assertEqual(len(partial), 1)
        self.assertFalse(partial[0].urgent)
        self.assertTrue(partial[0].minor)
        self.assertIs(findings[-1], partial[0], "참고는 맨 뒤")

        loud = _snapshot("proj", partial_paths=["/p/run"],
                         partial_details=[("/p/run", _denied("/p/run/locked"), 80 * GB)])
        partial = [item for item in scan_digest._findings([loud], None) if item.kind == scan_digest.FINDING_PARTIAL]
        self.assertTrue(partial[0].urgent)
        self.assertFalse(partial[0].minor)


class SummaryButtonTests(unittest.TestCase):
    def setUp(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui.scan_pages import SummaryPage

        self.page = SummaryPage()

    def tearDown(self):
        self.page.deleteLater()

    def place(self, path, minor):
        return unread.Place("id_a", "a", unread.STAGE_INNER, path, partial_read.DENIED, minor=minor)

    def test_only_small_places_make_a_quiet_reference_button(self):
        self.page.show_unread([self.place("/a/.cache", True), self.place("/a/.local", True)])
        button = self.page.unread_button
        self.assertTrue(button.isVisibleTo(self.page))
        self.assertEqual(button.text(), i18n.t("unread.button_minor", count=2))
        self.assertEqual(button.property("tone"), "quiet")

    def test_real_misses_are_counted_and_the_small_ones_are_mentioned(self):
        self.page.show_unread([self.place("/a/run/locked", False), self.place("/a/.cache", True)])
        button = self.page.unread_button
        self.assertEqual(button.text(), i18n.t("unread.button", count=1))
        self.assertNotEqual(button.property("tone"), "quiet")
        self.assertIn(i18n.t("unread.minor_count", count=1), button.toolTip())


class DialogTests(unittest.TestCase):
    def test_reference_rows_come_last_faint_and_marked(self):
        _app()
        i18n.set_language("ko")
        from smvwp.gui import theme, widgets
        from smvwp.gui.unread_dialog import COL_PATH, UnreadDialog

        places = [unread.Place("id_a", "a", unread.STAGE_INNER, "/a/.cache", partial_read.DENIED, minor=True),
                  unread.Place("id_a", "a", unread.STAGE_INNER, "/a/run/locked", partial_read.DENIED)]
        dialog = UnreadDialog(places, inspect=lambda *args: None)
        try:
            table = dialog.table
            self.assertEqual(table.item(0, COL_PATH).text(), "/a/run/locked")
            last = table.item(1, COL_PATH)
            self.assertEqual(last.data(widgets.CellDelegate.CHIP_ROLE)[0], i18n.t("unread.minor_chip"))
            self.assertEqual(last.foreground().color().name(), theme.TEXT_FAINT.lower())
            # 단계 알약은 알릴 것만, 참고는 따로
            self.assertEqual(dialog.stage_chips[unread.STAGE_INNER].text(),
                             i18n.t("unread.stage_count", stage=i18n.t("unread.stage.inner"), count=1))
            self.assertEqual(dialog.stage_chips["minor"].text(), i18n.t("unread.minor_stage", count=1))
        finally:
            dialog.deleteLater()


class StoreTests(unittest.TestCase):
    def test_partial_details_carry_what_was_read_of_that_folder(self):
        import tempfile
        from pathlib import Path

        from smvwp import detail_scan, scan_store
        from tests import support

        with tempfile.TemporaryDirectory() as tmp:
            conn = scan_store.connect(Path(tmp) / "data")
            try:
                scan_store.seed_checkpoints(conn, "acct-1", scan_store.BASELINE, 1, ["/acct/a"])
                checkpoint = scan_store.next_pending(conn, "acct-1", scan_store.BASELINE, 1)
                with patch("smvwp.detail_scan.subprocess.run", return_value=support.completed(
                        ["du"], stdout="1234\t/acct/a\n",
                        stderr="du: cannot read directory '/acct/a/.cache': Permission denied\n",
                        returncode=1)):
                    detail_scan.process_one_checkpoint(conn, checkpoint, 60)
                details = scan_store.partial_details(conn, "acct-1", 1)
            finally:
                conn.close()
        self.assertEqual(details[0][0], "/acct/a")
        self.assertEqual(details[0][2], 1234)
