"""'일부만 읽음' 상세 - 어디를 왜 못 읽었나 (`smvwp.partial_read`).

실기에서 상세 스캔에 '일부만 읽음 1곳' 만 떴다. 어느 하위 폴더를 왜 못 읽었는지 모르면
권한을 요청할지, 대상에서 뺄지, 저절로 풀리기를 기다릴지 정할 수 없다 (2026-12-07).
"""

from __future__ import annotations

import errno
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import detail_scan, i18n, partial_read, scan_store, scan_view, walker
from tests import support

GB = 1024 * 1024


class MessageTests(unittest.TestCase):
    def setUp(self):
        i18n.set_language("ko")

    def test_the_walker_message_keeps_its_first_line_and_adds_reasons_and_examples(self):
        message = partial_read.walker_message(
            7, {partial_read.DENIED: 5, partial_read.IO: 2},
            [("/acct/a/secret", partial_read.DENIED), ("/acct/a/disk/x.dat", partial_read.IO)])
        self.assertTrue(message.startswith("읽지 못한 항목 7개 (권한 없음 5 · 입출력 오류 2)"))

        part = partial_read.describe("/acct/a", message)
        self.assertEqual(part.count, 7)
        self.assertEqual(part.reasons, [(partial_read.DENIED, 5), (partial_read.IO, 2)])
        self.assertEqual(part.samples, [("/acct/a/disk/x.dat", partial_read.IO),
                                        ("/acct/a/secret", partial_read.DENIED)])
        self.assertTrue(part.known)

    def test_nothing_unreadable_leaves_no_message(self):
        self.assertIsNone(partial_read.walker_message(0, {}, []))

    def test_only_a_few_examples_are_kept(self):
        samples = [(f"/a/{index}", partial_read.DENIED) for index in range(20)]
        part = partial_read.describe("/a", partial_read.walker_message(
            20, {partial_read.DENIED: 20}, samples))
        self.assertEqual(part.count, 20)
        self.assertEqual(len(part.samples), partial_read.SAMPLES)

    def test_an_old_message_gives_the_count_only(self):
        """이 판 전에 잰 것은 '읽지 못한 항목 N개' 뿐이다 - 수만 알고 사유는 모른다."""

        part = partial_read.describe("/acct/a", "읽지 못한 항목 3개")
        self.assertEqual(part.count, 3)
        self.assertEqual(part.reasons, [])
        self.assertFalse(part.known)
        self.assertIn(i18n.t("partial.tip.old"), partial_read.tooltip([part], "/acct"))

    def test_du_lines_are_read_in_either_locale(self):
        stderr = "\n".join([
            "du: cannot read directory '/acct/a/private': Permission denied",
            "du: cannot access ‘/acct/a/old/f.bin’: Stale file handle",
            "du: '/acct/a/team' 디렉터리를 읽을 수 없음: 허가 거부",
            "du: fts_read failed: something odd",
        ])
        part = partial_read.describe("/acct/a", stderr)
        self.assertEqual(part.count, 3)
        self.assertEqual(part.reasons, [(partial_read.DENIED, 2), (partial_read.STALE, 1)])
        self.assertIn(("/acct/a/private", partial_read.DENIED), part.samples)
        self.assertIn(("/acct/a/old/f.bin", partial_read.STALE), part.samples)
        self.assertIn(("/acct/a/team", partial_read.DENIED), part.samples)

    def test_errors_are_sorted_by_errno(self):
        self.assertEqual(partial_read.reason_of(PermissionError(errno.EACCES, "x")),
                         partial_read.DENIED)
        self.assertEqual(partial_read.reason_of(OSError(errno.ESTALE, "x")), partial_read.STALE)
        self.assertEqual(partial_read.reason_of(OSError(errno.EIO, "x")), partial_read.IO)
        self.assertEqual(partial_read.reason_of(OSError(9999, "x")), partial_read.OTHER)

    def test_the_tooltip_says_where_how_many_why_and_what_to_do(self):
        part = partial_read.describe("/acct/proj", partial_read.walker_message(
            4, {partial_read.DENIED: 3, partial_read.STALE: 1},
            [("/acct/proj/hidden", partial_read.DENIED)]))
        tip = partial_read.tooltip([part], "/acct")
        self.assertIn("proj", tip)
        self.assertNotIn("/acct/proj", tip)              # 계정 경로는 덜어 낸다
        self.assertIn("4", tip)
        self.assertIn("권한 없음 3", tip)
        self.assertIn("hidden", tip)
        self.assertIn(i18n.t("partial.do.denied"), tip)
        self.assertIn(i18n.t("partial.do.stale"), tip)
        self.assertNotIn(i18n.t("partial.do.io"), tip)   # 없는 사유의 할 일은 안 쓴다

    def test_the_english_texts_exist(self):
        i18n.set_language("en")
        self.addCleanup(i18n.set_language, "ko")
        for key in partial_read.REASONS:
            self.assertNotIn("partial.", partial_read.reason_name(key))
            self.assertNotIn("partial.", i18n.t(f"partial.do.{key}"))


class WalkerTests(unittest.TestCase):
    """순회가 못 읽은 하위 폴더의 경로와 사유를 남긴다."""

    def setUp(self):
        i18n.set_language("ko")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "acct"
        for name in ("open", "secret"):
            (self.root / name).mkdir(parents=True)
            (self.root / name / "f.bin").write_bytes(b"x" * 5000)

    def _walk(self, failing: str, error: OSError):
        real = os.scandir

        def flaky(path, *args, **kwargs):
            if str(path).endswith(failing):
                raise error
            return real(path, *args, **kwargs)

        with patch("smvwp.walker.os.scandir", side_effect=flaky):
            return walker.walk_tree(str(self.root), max_depth=2, workers=2)

    def test_a_denied_folder_is_named_with_its_reason(self):
        outcome = self._walk("secret", PermissionError(errno.EACCES, "Permission denied"))
        self.assertTrue(outcome.partial)
        self.assertTrue(outcome.error_message.startswith("읽지 못한 항목 1개"))
        part = partial_read.describe(str(self.root), outcome.error_message)
        self.assertEqual(part.reasons, [(partial_read.DENIED, 1)])
        self.assertEqual(len(part.samples), 1)
        self.assertTrue(part.samples[0][0].endswith("secret"), part.samples)

    def test_a_stale_handle_is_told_apart_from_a_permission(self):
        outcome = self._walk("secret", OSError(errno.ESTALE, "Stale file handle"))
        part = partial_read.describe(str(self.root), outcome.error_message)
        self.assertEqual(part.reasons, [(partial_read.STALE, 1)])

    def test_a_clean_walk_has_no_message(self):
        outcome = walker.walk_tree(str(self.root), max_depth=2, workers=2)
        self.assertFalse(outcome.partial)
        self.assertIsNone(outcome.error_message)


class StoreTests(unittest.TestCase):
    """체크포인트 -> 스캔 현황 -> 남긴 요약 -> 화면 파일까지 사유 글이 따라간다."""

    def test_partial_details_carry_the_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = scan_store.connect(Path(tmp) / "data")
            try:
                scan_store.seed_checkpoints(conn, "acct-1", scan_store.BASELINE, 1, ["/acct/a"])
                checkpoint = scan_store.next_pending(conn, "acct-1", scan_store.BASELINE, 1)
                with patch("smvwp.detail_scan.subprocess.run", return_value=support.completed(
                        ["du"], stdout="1234\t/acct/a\n",
                        stderr="du: cannot read directory '/acct/a/private': Permission denied\n",
                        returncode=1)):
                    detail_scan.process_one_checkpoint(conn, checkpoint, 60)
                details = scan_store.partial_details(conn, "acct-1", 1)
            finally:
                conn.close()
        self.assertEqual(len(details), 1)
        path, message, size_kb = details[0]   # 읽은 양도 (2026-12-21 - 작은 자리는 참고로)
        self.assertEqual(path, "/acct/a")
        self.assertEqual(size_kb, 1234)
        part = partial_read.describe(path, message)
        self.assertEqual(part.samples, [("/acct/a/private", partial_read.DENIED)])

    def test_the_view_file_gives_tuples_back(self):
        from smvwp import scan_status

        entry = scan_status.AccountScanSnapshot(
            account_id="a", account_name="a", last_completed_generation=2, top_paths=[],
            growth=[], pending_baseline_count=0, partial_paths=["/a/x"],
            partial_details=[("/a/x", "읽지 못한 항목 1개")])
        body = scan_view._plain(entry)
        self.assertEqual(body["partial_details"], [["/a/x", "읽지 못한 항목 1개"]])
        again = scan_view._account(body)
        self.assertEqual(again.partial_details, [("/a/x", "읽지 못한 항목 1개")])

    def test_the_summary_format_moved_on(self):
        """남겨 둔 요약에 사유 글이 없으면 옛 것으로 보고 다시 만든다."""

        from smvwp import scan_status

        self.assertGreaterEqual(scan_status.SUMMARY_FORMAT, 9)


class ScreenTests(unittest.TestCase):
    """상세 스캔 화면 - 칸의 글에 가장 많은 사유, 툴팁에 어디를 왜."""

    def setUp(self):
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")
        self.message = partial_read.walker_message(
            6, {partial_read.DENIED: 5, partial_read.IO: 1},
            [("/data/eda/proj/locked", partial_read.DENIED)])

    def _entry(self, **kwargs):
        values = dict(
            account_id="a", baseline_done=900, baseline_total=1000, pending_baseline_count=0,
            measured_kb=100 * GB, eta_seconds=None,
            current_scan_at="2026-12-04T15:10:00+00:00", last_completed_generation=3,
            failed_count=0, partial_paths=["/data/eda/proj"],
            partial_details=[("/data/eda/proj", self.message)],
        )
        values.update(kwargs)
        return SimpleNamespace(**values)

    def test_the_warning_chip_names_the_reason_and_the_tooltip_the_place(self):
        from smvwp.gui import scan_pages

        account = SimpleNamespace(account_id="a", name="eda", path="/data/eda")
        (text, kind, tip), = scan_pages.missing_chips(self._entry(), account)
        self.assertEqual((text, kind), ("못 읽은 곳 6 · 권한 없음", "tier_warn"))
        self.assertIn("proj", tip)
        self.assertIn("locked", tip)
        self.assertIn(i18n.t("partial.do.denied"), tip)
        self.assertIn(i18n.t("unread.where_all"), tip)

    def test_only_small_places_are_a_quiet_reference(self):
        """2026-12-21 사용자 "1GB 미만이면 그냥 참고 차원으로" - 이 화면들은 그 뒤에도 '일부만 읽음' 으로 알렸다."""

        from smvwp.gui import scan_pages

        account = SimpleNamespace(account_id="a", name="eda", path="/data/eda")
        entry = self._entry(partial_details=[("/data/eda/proj", self.message, 200 * 1024)])
        (text, kind, _tip), = scan_pages.missing_chips(entry, account)
        self.assertEqual((text, kind), ("참고 · 못 연 곳 6 · 권한 없음", "soft"))
        self.assertEqual(scan_pages.missing_chips(self._entry(partial_paths=[], partial_details=[]), account), [])

    def test_a_folder_never_measured_says_why_too(self):
        from smvwp.gui import scan_pages

        account = SimpleNamespace(account_id="a", name="eda", path="/data/eda")
        entry = self._entry(partial_paths=[], partial_details=[], failed_count=1,
                            failed_paths=[("/data/eda/flat", "900초 내에 끝나지 않았고 하위 디렉터리도 없습니다")])
        (text, _kind, tip), = scan_pages.missing_chips(entry, account)
        self.assertEqual(text, "못 읽은 곳 1 · 시간 초과")
        self.assertIn("/data/eda/flat", tip)
        self.assertNotIn("제외", tip, "폴더 하나를 스캔에서 빼는 설정은 없다")

    def test_an_old_view_without_details_still_counts(self):
        from smvwp.gui import scan_pages

        account = SimpleNamespace(account_id="a", name="eda", path="/data/eda")
        entry = self._entry()
        del entry.partial_details
        (text, _kind, tip), = scan_pages.missing_chips(entry, account)
        self.assertEqual(text, "못 읽은 곳 1", "'기타' 는 아무 말도 아니다")
        self.assertIn("proj", tip)

    def test_the_account_table_and_band_carry_the_details(self):
        from smvwp.gui.scan_pages import AccountsPage, SCAN_ACCT_NOTE

        page = AccountsPage()
        self.addCleanup(page.deleteLater)
        account = SimpleNamespace(account_id="a", name="eda", path="/data/eda", kind="project")
        page.show_accounts(SimpleNamespace(accounts=[self._entry()]), [account], running=False)

        note = page.table.item(0, SCAN_ACCT_NOTE)
        self.assertEqual(note.text(), "못 읽은 곳 6 · 권한 없음")
        self.assertIn("locked", note.toolTip())
        self.assertEqual(page.band.chip_texts(), ["못 읽은 곳이 있는 계정 1"], "계정들의 수를 더하지 않는다")
        opened = []
        page.unread_opened.connect(opened.append)
        page.table.cellClicked.emit(0, 0)
        page.table.cellClicked.emit(0, SCAN_ACCT_NOTE)
        self.assertEqual(opened, ["a"], "비고를 누르면 그 계정의 목록으로")


if __name__ == "__main__":
    unittest.main()
