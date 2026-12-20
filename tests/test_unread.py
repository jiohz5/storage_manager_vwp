"""못 읽은 곳 - 어디를 어느 단계에서 왜, 그래서 무엇을 못 얻었나 (2026-12-16).

사용자: "지금 권한이 어디가 없는지, 없어서 들어가질 못했는지, 어떤 단계로 실패했는지를 알아야 될 것 같고,
그래서 뭘 못 얻은 건지도". 예전에는 요약에 "재지 못한 경로 N곳" · "덜 세어진 경로 N곳" 한 줄씩이었고, 순회가
남긴 보기 경로가 들어가지 못한 폴더인지 정보를 못 읽은 파일인지도 갈리지 않았다.
"""

from __future__ import annotations

import errno
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import i18n, partial_read, unread, walker


def _snapshot(name="cae", **kwargs):
    values = dict(account_id=f"id_{name}", account_name=name, unavailable_reason=None, unavailable_detail="",
                  failed_paths=[], partial_details=[])
    values.update(kwargs)
    return SimpleNamespace(**values)


class WalkerKindTests(unittest.TestCase):
    """순회가 보기마다 들어가지 못한 폴더인지 정보를 못 읽은 파일인지 남긴다."""

    def setUp(self):
        i18n.set_language("ko")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "acct"
        for name in ("open", "secret"):
            (self.root / name).mkdir(parents=True)
            (self.root / name / "f.bin").write_bytes(b"x" * 5000)

    def test_a_folder_it_could_not_open_is_marked_as_a_folder(self):
        real = os.scandir

        def flaky(path, *args, **kwargs):
            if str(path).endswith("secret"):
                raise PermissionError(errno.EACCES, "Permission denied")
            return real(path, *args, **kwargs)

        with patch("smvwp.walker.os.scandir", side_effect=flaky):
            outcome = walker.walk_tree(str(self.root), max_depth=2, workers=2)
        self.assertIn("\n-d ", outcome.error_message)
        self.assertIn("% dir\t1", outcome.error_message)
        part = partial_read.describe(str(self.root), outcome.error_message)
        self.assertEqual(part.sample_kinds, [partial_read.KIND_DIR])
        self.assertEqual(part.kinds, {partial_read.KIND_DIR: 1})

    def test_folders_push_file_examples_out_when_the_samples_are_full(self):
        walk = walker.ParallelWalker.__new__(walker.ParallelWalker)
        walk._fail_lock = __import__("threading").Lock()
        walk._fail_reasons, walk._fail_samples, walk._fail_kinds = {}, [], {}
        for index in range(partial_read.SAMPLES):
            walk._note_unreadable(f"/a/f{index}", partial_read.IO, partial_read.KIND_FILE)
        walk._note_unreadable("/a/locked", partial_read.DENIED, partial_read.KIND_DIR)
        self.assertIn(("/a/locked", partial_read.DENIED, partial_read.KIND_DIR), walk._fail_samples)
        self.assertEqual(walk._fail_kinds, {partial_read.KIND_FILE: 5, partial_read.KIND_DIR: 1})


class MessageTests(unittest.TestCase):
    def test_an_old_message_is_still_read_with_unknown_kinds(self):
        old = "읽지 못한 항목 2개 (권한 없음 2)\n# denied\t2\n- /a/x\tdenied\n- /a/y\tdenied"
        part = partial_read.describe("/a", old)
        self.assertEqual(part.samples, [("/a/x", "denied"), ("/a/y", "denied")])
        self.assertEqual(part.sample_kinds, ["", ""])

    def test_du_cannot_read_directory_is_a_folder(self):
        text = ("du: cannot read directory '/a/b': Permission denied\n"
                "du: cannot access '/a/c.dat': Input/output error")
        part = partial_read.describe("/a", text)
        self.assertEqual(part.sample_kinds, [partial_read.KIND_DIR, ""])


class StageTests(unittest.TestCase):
    def test_each_failure_is_put_at_its_stage_with_what_was_lost(self):
        message = partial_read.walker_message(
            9, {partial_read.DENIED: 8, partial_read.IO: 1},
            [("/proj/cae/run/locked", partial_read.DENIED, partial_read.KIND_DIR),
             ("/proj/cae/run/a.dat", partial_read.IO, partial_read.KIND_FILE)],
            {partial_read.KIND_DIR: 8, partial_read.KIND_FILE: 1})
        snap = _snapshot(
            failed_paths=[("/proj/cae/secret", "du: cannot read directory '/proj/cae/secret': Permission denied"),
                          ("/proj/cae/big/deep", "600초 내에 끝나지 않았고 하위 디렉터리도 없습니다")],
            partial_details=[("/proj/cae/run", message), ("/proj/cae/closed", partial_read.walker_message(
                1, {partial_read.DENIED: 1}, [("/proj/cae/closed", partial_read.DENIED, partial_read.KIND_DIR)]))],
        )
        places = unread.from_account(snap, "/proj/cae")
        by_path = {place.path: place for place in places}

        top = by_path["/proj/cae/secret"]
        self.assertEqual((top.stage, top.reason, top.entered), (unread.STAGE_TOP, partial_read.DENIED, False))
        self.assertIn(unread.LOST_OWNERS, top.lost)
        self.assertEqual(by_path["/proj/cae/big/deep"].stage, unread.STAGE_TIMEOUT)
        self.assertTrue(by_path["/proj/cae/big/deep"].entered)
        inner = by_path["/proj/cae/run/locked"]
        self.assertEqual((inner.stage, inner.entered), (unread.STAGE_INNER, False))
        self.assertEqual(inner.checkpoint, "/proj/cae/run")
        file = by_path["/proj/cae/run/a.dat"]
        self.assertEqual((file.stage, file.reason, file.lost), (unread.STAGE_FILE, partial_read.IO, (unread.LOST_FILE,)))
        # 9개 중 보기 2개 - 나머지 7개는 그 체크포인트의 마지막 줄에
        self.assertEqual(sum(place.more for place in places if place.checkpoint == "/proj/cae/run"), 7)
        # 맨 위 폴더 자체를 열지 못한 '일부만 읽음' 은 맨 위 폴더 단계
        self.assertEqual(by_path["/proj/cae/closed"].stage, unread.STAGE_TOP)

    def test_an_account_skipped_at_the_entrance_loses_everything(self):
        snap = _snapshot(unavailable_reason="unreadable", unavailable_detail="Permission denied: '/proj/cae'")
        place = unread.from_account(snap, "/proj/cae")[0]
        self.assertEqual((place.stage, place.reason, place.lost), (unread.STAGE_ACCOUNT, partial_read.DENIED,
                                                                   (unread.LOST_ALL,)))
        self.assertFalse(place.entered)

    def test_an_old_partial_with_only_a_count_is_unknown(self):
        snap = _snapshot(partial_details=[("/proj/cae/run", "읽지 못한 항목 3개")])
        place = unread.from_account(snap, "/proj/cae")[0]
        self.assertEqual((place.stage, place.more), (unread.STAGE_UNKNOWN, 2))

    def test_collect_puts_the_entrance_first(self):
        snapshot = SimpleNamespace(accounts=[
            _snapshot("b", failed_paths=[("/b/x", "Permission denied")]),
            _snapshot("a", unavailable_reason="empty"),
        ])
        places = unread.collect(snapshot, {"id_a": "/a", "id_b": "/b"})
        self.assertEqual([place.stage for place in places], [unread.STAGE_ACCOUNT, unread.STAGE_TOP])
        self.assertEqual(places[0].reason, unread.REASON_EMPTY)


class DialogTests(unittest.TestCase):
    def setUp(self):
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")
        snap = _snapshot(
            failed_paths=[("/proj/cae/secret", "Permission denied")],
            partial_details=[("/proj/cae/run", partial_read.walker_message(
                1, {partial_read.IO: 1}, [("/proj/cae/run/a.dat", partial_read.IO, partial_read.KIND_FILE)]))])
        self.places = unread.collect(SimpleNamespace(accounts=[snap]), {"id_cae": "/proj/cae"})

    def test_the_dialog_lists_stage_reason_entered_and_lost(self):
        from smvwp.gui.unread_dialog import COL_ENTERED, COL_LOST, COL_STAGE, UnreadDialog

        dialog = UnreadDialog(self.places)
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual(dialog.table.item(0, COL_STAGE).text(), "맨 위 폴더")
        self.assertEqual(dialog.table.item(0, COL_ENTERED).text(), "못 들어감")
        self.assertIn("주인별", dialog.table.item(0, COL_LOST).text())
        self.assertEqual(dialog.table.item(1, COL_STAGE).text(), "파일")
        self.assertIn("ls -ld /proj/cae/secret", dialog.table.item(0, COL_STAGE).toolTip())
        self.assertEqual(set(dialog.stage_chips), {unread.STAGE_TOP, unread.STAGE_FILE})
        text = dialog.copy()
        self.assertEqual(len(text.splitlines()), 3)
        self.assertIn("/proj/cae/run/a.dat", text)

    def test_choosing_a_row_says_why_it_could_not_be_opened_and_what_that_means(self):
        """2026-12-20 사용자 "권한 없어 못 열어 본 프로젝트의 사유가 무엇인지 좀 더 잘? 무슨 의미인지도". 사유는
        '권한 없음' 한 마디, 할 일은 줄 툴팁에만 있었다."""

        from smvwp import access_why
        from smvwp.gui import paint_guard
        from smvwp.gui.unread_dialog import UnreadDialog

        looked = []

        def inspect(path):
            looked.append(path)
            return access_why.Access(path=path, verdict=access_why.VERDICT_NO_BOTH, mode=0o750, bits="rwxr-x---",
                                     owner="kim", group="proj_a", user="jioh", who=access_why.WHO_OTHER)

        dialog = UnreadDialog(self.places, inspect=inspect)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.table.currentRow(), 0, "첫 줄을 골라 둔다 - 까닭이 바로 보이게")
        why = dialog.why
        self.assertEqual(looked, ["/proj/cae/secret"], "권한 없음인 자리만 stat 한다 (안은 읽지 않는다)")
        self.assertEqual(why.reason_chip.text(), "권한 없음")
        self.assertIn("계정 바로 아래 폴더를 열지 못했습니다", why.meaning.text())
        self.assertFalse(why.boxes.isHidden())
        self.assertEqual((why.boxes.who(), why.boxes.bits()), (access_why.WHO_OTHER, "rwxr-x---"))
        self.assertIn("jioh", why.verdict.text())
        self.assertIn("'남'", why.verdict.text())
        self.assertIn("kim", why.todo.text(), "주인에게 받으라고")
        self.assertIn("proj_a", why.todo.text())
        self.assertIn("주인별", why.lost.text())
        with patch.object(paint_guard.logger, "error") as error:
            dialog.grab()
        error.assert_not_called()

        # 둘째 줄 (파일 하나 · 입출력 오류) - 권한 그림 대신 그 사유의 할 일
        dialog.table.selectRow(1)
        self.assertEqual(looked, ["/proj/cae/secret"])
        self.assertTrue(why.boxes.isHidden())
        self.assertEqual(why.reason_chip.text(), "입출력 오류")
        self.assertIn("저장 장치", why.todo.text())

    def test_the_permission_is_read_off_the_window_thread(self):
        """실제 창은 stat 을 작업 스레드에서 (NFS 가 느려도 창이 서지 않게) - 오는 동안 '읽는 중', 온 뒤 칸 그림."""

        from smvwp import access_why
        from smvwp.gui import unread_dialog

        held = []
        with patch.object(unread_dialog.AccessLookup, "start", lambda worker, *args: held.append((worker, args))), \
                patch.object(access_why, "inspect", lambda path: access_why.Access(
                    path=path, verdict=access_why.VERDICT_NO_READ, mode=0o711, bits="rwx--x--x", owner="kim",
                    group="proj_a", user="jioh", who=access_why.WHO_OTHER)):
            dialog = unread_dialog.UnreadDialog(self.places)
            self.addCleanup(dialog.close)
            self.assertIn("읽는 중", dialog.why.verdict.text())
            self.assertTrue(dialog.why.boxes.isHidden())
            worker, args = held[0]
            worker._run(*args)
        self.assertIn("목록 읽기(r)", dialog.why.verdict.text())
        self.assertFalse(dialog.why.boxes.isHidden())
        dialog.table.selectRow(1)
        dialog.table.selectRow(0)
        self.assertEqual(len(held), 1, "한 번 읽은 자리는 기억한다")

    def test_a_folder_that_opens_now_says_so(self):
        from smvwp import access_why
        from smvwp.gui.unread_dialog import UnreadDialog

        dialog = UnreadDialog(self.places, inspect=lambda path: access_why.Access(
            path=path, verdict=access_why.VERDICT_OPEN_NOW, mode=0o755, bits="rwxr-xr-x", owner="kim",
            group="proj_a", user="jioh", who=access_why.WHO_OTHER))
        self.addCleanup(dialog.close)
        self.assertIn("지금", dialog.why.verdict.text())
        self.assertIn("jioh", dialog.why.verdict.text())

    def test_the_summary_shows_a_button_only_when_something_is_unread(self):
        from smvwp.gui.scan_pages import SummaryPage

        page = SummaryPage()
        page.show_unread([])
        self.assertTrue(page.unread_button.isHidden())
        page.show_unread(self.places)
        self.assertFalse(page.unread_button.isHidden())
        self.assertEqual(page.unread_button.text(), "못 읽은 곳 2")
        dialog = page.open_unread()
        self.assertEqual(dialog.table.rowCount(), 2)
        dialog.close()


if __name__ == "__main__":
    unittest.main()
