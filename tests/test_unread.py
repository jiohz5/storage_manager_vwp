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

from smvwp import i18n, partial_read, raw_names, unread, walker
from tests.support import said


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


def _places(snap, root):
    """옛 판이 쟀거나 통째로 못 잰 폴더만 있는 계정의 목록 - 이름으로 남긴 줄이 없는 바퀴 (`unread.read` 가 하는 대로)."""

    return unread.arranged(
        unread._lost(snap.account_id, snap.account_name, root, snap.unavailable_reason, snap.unavailable_detail,
                     snap.failed_paths)
        + unread.from_samples(snap.account_id, snap.account_name, root, snap.partial_details))


class UnknownReasonTests(unittest.TestCase):
    """이 판이 모르는 까닭 - 더 새 판이 남겼거나 옛 기록 (2027-01-02). 예전에는 화면에 `unread.reason.xxx` 가 그대로
    보였다."""

    def setUp(self):
        i18n.set_language("ko")

    def test_it_reads_as_other_not_as_a_key(self):
        self.assertEqual(unread.reason_name("quota"), partial_read.reason_name(partial_read.OTHER))
        for reason in (unread.REASON_EMPTY, unread.REASON_TIMEOUT, unread.REASON_SILENT, *partial_read.REASONS):
            self.assertNotIn(".", unread.reason_name(reason))

    def test_what_to_do_about_it_is_a_sentence_too(self):
        from smvwp.gui import unread_page

        place = unread.Place("id", "acct", unread.STAGE_INNER, "/a/b", "quota")
        self.assertEqual(unread_page.todo_line(place), i18n.t("unread.do.unknown"))
        self.assertEqual(unread_page.do_text("quota"), i18n.t("unread.do.unknown"))
        self.assertEqual(unread_page.do_text(unread.REASON_EMPTY), i18n.t("unread.do.empty"))


class StageTests(unittest.TestCase):
    def setUp(self):
        i18n.set_language("ko")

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
        places = _places(snap, "/proj/cae")
        by_path = {place.path: place for place in places}

        top = by_path["/proj/cae/secret"]
        self.assertEqual((top.stage, top.reason, top.entered), (unread.STAGE_TOP, partial_read.DENIED, False))
        self.assertIn(unread.LOST_OWNERS, top.lost)
        slow = by_path["/proj/cae/big/deep"]
        self.assertEqual((slow.stage, slow.reason, slow.entered), (unread.STAGE_FAILED, unread.REASON_TIMEOUT, None))
        inner = by_path["/proj/cae/run/locked"]
        self.assertEqual((inner.stage, inner.entered), (unread.STAGE_INNER, False))
        self.assertEqual(inner.checkpoint, "/proj/cae/run")
        file = by_path["/proj/cae/run/a.dat"]
        self.assertEqual((file.stage, file.reason, file.lost), (unread.STAGE_FILE, partial_read.IO, (unread.LOST_FILE,)))
        # 9개 중 보기 2개 - 나머지 7개는 그 체크포인트의 마지막 줄에
        self.assertEqual(sum(place.more for place in places if place.checkpoint == "/proj/cae/run"), 7)
        # 맨 위 폴더 자체를 열지 못한 '일부만 읽음' 은 맨 위 폴더 단계
        self.assertEqual(by_path["/proj/cae/closed"].stage, unread.STAGE_TOP)

    def test_a_folder_given_up_on_says_what_happened_to_it(self):
        """권한이 아닌 까닭까지 '계정 바로 아래 폴더를 열지 못했습니다' · '저절로 쪼개 다시 잽니다' 라고 했다. 하위 폴더 없이
        파일만 너무 많은 폴더는 쪼갤 수 없고, 저장소가 답하지 않은 폴더는 다음 바퀴에 풀린다."""

        snap = _snapshot(failed_paths=[
            ("/proj/cae/flat", "900초 내에 끝나지 않았고 하위 디렉터리도 없습니다"),
            ("/proj/cae/mute", "E-DX1 NoAnswer: [Errno 110] 30초 안에 저장소가 답하지 않았습니다: /proj/cae/mute"),
            ("/proj/cae/odd", "E-DX2 OperationalError: database is locked")])
        places = {place.path.rsplit("/", 1)[1]: place for place in _places(snap, "/proj/cae")}
        self.assertEqual({place.stage for place in places.values()}, {unread.STAGE_FAILED})
        self.assertEqual({name: place.reason for name, place in places.items()},
                         {"flat": unread.REASON_TIMEOUT, "mute": unread.REASON_SILENT, "odd": partial_read.OTHER})
        self.assertEqual(unread.about(places["flat"]), "시간 초과")
        self.assertEqual(unread.about(places["mute"]), "저장소 답 없음")
        self.assertIn("database is locked", unread.about(places["odd"]), "'기타' 뿐이면 남은 글이 전부다")
        self.assertFalse(any(place.minor for place in places.values()))

    def test_an_account_skipped_at_the_entrance_loses_everything(self):
        snap = _snapshot(unavailable_reason="unreadable", unavailable_detail="Permission denied: '/proj/cae'")
        place = _places(snap, "/proj/cae")[0]
        self.assertEqual((place.stage, place.reason, place.lost), (unread.STAGE_ACCOUNT, partial_read.DENIED,
                                                                   (unread.LOST_ALL,)))
        self.assertFalse(place.entered)

    def test_an_old_partial_with_only_a_count_is_unknown(self):
        snap = _snapshot(partial_details=[("/proj/cae/run", "읽지 못한 항목 3개")])
        place = _places(snap, "/proj/cae")[0]
        self.assertEqual((place.stage, place.more), (unread.STAGE_UNKNOWN, 2))

    def test_the_entrance_comes_first(self):
        places = _places(_snapshot("a", unavailable_reason="empty", failed_paths=[("/a/x", "Permission denied")]), "/a")
        self.assertEqual([place.stage for place in places], [unread.STAGE_ACCOUNT, unread.STAGE_TOP])
        self.assertEqual(places[0].reason, unread.REASON_EMPTY)


class GroupTests(unittest.TestCase):
    """많을 때 어디를 볼지 - 세 묶음과, 자리가 갈라지는 첫 폴더."""

    ROOT = "/proj/cae"

    def place(self, inside, stage=unread.STAGE_INNER, **kwargs):
        kwargs.setdefault("reason", "" if stage in unread.SKIPPED_STAGES else partial_read.DENIED)
        path = f"{self.ROOT}/{inside}" if inside else self.ROOT
        return unread.Place("a", "cae", stage, path, **kwargs)

    def test_unread_places_come_first_then_what_was_left_out_then_the_small_ones(self):
        places = unread.arranged([self.place("home/.cache", minor=True), self.place(".snapshot", unread.STAGE_SNAPSHOT),
                                  self.place("run/locked")])
        self.assertEqual([unread.group_of(place) for place in places], [unread.UNREAD, unread.SKIPPED, unread.MINOR])

    def test_the_folder_where_they_part_is_the_one_to_name(self):
        places = [self.place(f"proj/front/case{n}/x") for n in range(5)] + [self.place("proj/rear/x", more=3)]
        found = unread.by_folder(places, self.ROOT)
        self.assertEqual(found, [("proj/front", 5), ("proj/rear", 4)], "모두 proj 아래인 것은 아무 말도 아니다")
        self.assertEqual([unread.is_under(place, "proj/rear", self.ROOT) for place in places], [False] * 5 + [True])
        self.assertFalse(unread.is_under(self.place("proj/rear2/x"), "proj/rear", self.ROOT))

    def test_files_right_under_the_account_belong_to_no_folder(self):
        loose = self.place("", unread.STAGE_LOOSE, files=3, size_kb=2048)
        self.assertEqual(unread.by_folder([loose], self.ROOT), [])
        self.assertEqual(unread.by_folder([loose, self.place("run/x")], self.ROOT), [("run/x", 1)])

    def test_a_link_says_which_account_measures_what_it_points_at(self):
        accounts = [SimpleNamespace(name="vol2", path="/vol2"), SimpleNamespace(name="work", path="/vol2/work/")]
        link = self.place("work", unread.STAGE_LINK, note="/vol2/work/run")
        self.assertEqual(unread.measured_by(link, accounts), "work", "더 가까운 계정")
        near = self.place("deep/up", unread.STAGE_LINK, note="../../../vol2/x")
        self.assertEqual(unread.measured_by(near, [SimpleNamespace(name="v", path="/proj/vol2")]), "")
        self.assertEqual(unread.measured_by(self.place("w", unread.STAGE_LINK, note="/vol9/x"), accounts), "")


class _PageCase(unittest.TestCase):
    def setUp(self):
        from smvwp.gui import path_actions
        from tests.test_gui_smoke import _app

        self.app = _app()
        i18n.set_language("ko")
        self.account = SimpleNamespace(account_id="id_cae", name="cae", path="/proj/cae")
        # 지어낸 경로를 진짜로 찾아보지 않는다 - 주인을 묻는 것만 모은다
        self.owners_asked = []
        for patcher in (patch.object(path_actions.OwnerLookup, "start", lambda worker, paths: self.owners_asked.extend(paths)),
                        patch.object(path_actions.OwnerLookup, "_known", {}),
                        patch.object(path_actions.OwnerLookup, "_mtimes", {})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def place(self, inside, stage=unread.STAGE_INNER, reason=partial_read.DENIED, **kwargs):
        path = f"/proj/cae/{inside}" if inside else "/proj/cae"
        return unread.Place("id_cae", "cae", stage, path, "" if stage in unread.SKIPPED_STAGES else reason, **kwargs)

    def page(self, places=None, inspect=lambda path: None, accounts=(), **listing):
        """그 계정을 고르고 목록이 온 쪽. `places` 가 None 이면 아직 안 왔다."""

        from smvwp.gui.unread_page import UnreadPage

        page = UnreadPage(inspect=inspect)
        self.addCleanup(page.deleteLater)
        page.show_account(Path("."), self.account, SimpleNamespace(last_completed_generation=1), accounts)
        if places is not None:
            listing.setdefault("scanned_at", "2026-12-28T18:40:00+00:00")
            page._on_listing(("id_cae", unread.Listing(unread.arranged(places), **listing)))
        return page

    def rows(self, page, column=0):
        return [page.table.item(row, column).text() for row in range(page.table.rowCount())]


class PageTests(_PageCase):
    """'못 읽은 곳 · 뺀 곳' 쪽 (2026-12-29 사용자 "어디를 못 읽었는지도 좀 잘 보여 줘. 다 돌았는데 제외한 dir 이 뭔지 좀")."""

    def setUp(self):
        super().setUp()
        self.places = [
            self.place("secret", unread.STAGE_TOP, owner="kim", mode=0o40700),
            self.place("run/scratch", unread.STAGE_FILE, partial_read.IO, files=132, note="a.dat"),
            self.place(".snapshot", unread.STAGE_SNAPSHOT),
            self.place("work", unread.STAGE_LINK, note="/vol2/work"),
            self.place("", unread.STAGE_LOOSE, files=37, size_kb=2048),
            self.place("home/.cache", minor=True),
        ]

    def test_every_place_has_what_it_is_and_why(self):
        from smvwp.gui.unread_page import COL_MODE, COL_OWNER, COL_REASON, COL_STAGE

        page = self.page(self.places)
        self.assertEqual(self.rows(page), ["secret", "run/scratch", "(계정 바로 아래)", "work", ".snapshot", "home/.cache"])
        self.assertEqual(self.rows(page, COL_STAGE),
                         ["맨 위 폴더", "파일", "낱개 파일", "링크", "스냅샷", "안쪽 폴더"])
        self.assertEqual(self.rows(page, COL_REASON), [
            "권한 없음", "입출력 오류 · 파일 132개", "파일 37개 · 2.0 MB", "→ /vol2/work", "되돌리기용 사본", "권한 없음"])
        self.assertEqual(self.rows(page, COL_OWNER)[:2], ["kim", "…"], "스캔이 본 주인은 바로")
        self.assertEqual(self.rows(page, COL_MODE)[0], "rwx------")
        self.assertEqual(page.band.value.text(), "못 읽은 곳 2")
        self.assertEqual(page.band.chip_texts(),
                         ["권한 없음 1", "입출력 오류 1", "낱개 파일 37개 · 2.0 MB", "링크 1", "스냅샷 1"])

    def test_the_owner_the_scan_saw_stays_when_it_cannot_be_asked_now(self):
        """닫힌 폴더 안은 지금 이 창이 못 물어볼 수 있다 ('?') - 스캔이 본 이름을 지우지 않는다. 지워진 자리는 취소선."""

        from smvwp.gui.unread_page import COL_OWNER

        page = self.page([self.place("shut", owner="kim"), self.place("removed", owner="lee"), self.place("moved", owner="park")])
        self.assertEqual(sorted(self.owners_asked), ["/proj/cae/moved", "/proj/cae/removed", "/proj/cae/shut"])
        page.paths._owner_pending = {"/proj/cae/shut": "?", "/proj/cae/removed": i18n.t("paths.owner.gone"),
                                     "/proj/cae/moved": "choi"}
        page.paths.flush_owners()
        self.assertEqual(dict(zip(self.rows(page), self.rows(page, COL_OWNER))),
                         {"shut": "kim", "removed": i18n.t("paths.owner.gone"), "moved": "choi"})
        struck = {page.table.item(row, 0).text() for row in range(3) if page.table.item(row, 0).font().strikeOut()}
        self.assertEqual(struck, {"removed"})

    def test_the_list_to_hand_over_has_the_whole_path_and_the_reason(self):
        text = self.page(self.places).paths.report_text()
        line = next(line for line in text.splitlines() if "/proj/cae/run/scratch" in line)
        self.assertIn("입출력 오류", line)
        self.assertIn("/proj/cae", text.splitlines()[0])

    def test_reference_rows_come_last_faint_and_marked(self):
        from smvwp.gui import theme, widgets
        from smvwp.gui.unread_page import COL_PATH, COL_STAGE

        table = self.page(self.places).table
        last = table.item(table.rowCount() - 1, COL_PATH)
        self.assertEqual(last.data(widgets.CellDelegate.CHIP_ROLE)[0], i18n.t("unread.minor_chip"))
        self.assertEqual(last.foreground().color().name(), theme.TEXT_FAINT.lower())
        self.assertEqual(table.item(table.rowCount() - 1, COL_STAGE).data(widgets.CellDelegate.CHIP_ROLE)[1], "soft")

    def test_only_one_group_at_a_time(self):
        page = self.page(self.places)
        self.assertEqual([button.text() for button in page.groups.buttons.values()],
                         ["전부 6", "못 읽은 곳 2", "뺀 곳 3", "참고 1"])
        page.groups.buttons[unread.SKIPPED].click()
        self.assertEqual(self.rows(page), ["(계정 바로 아래)", "work", ".snapshot"])
        self.assertEqual(page.why.title.text(), "왜 뺐나")
        self.assertTrue(page.why.reason_chip.isHidden() and page.why.entered_chip.isHidden())
        page.show_group(unread.MINOR)      # 요약의 알약이 부르는 길
        self.assertEqual(self.rows(page), ["home/.cache"])
        self.assertEqual(page.groups.current(), unread.MINOR)

    def test_a_group_asked_for_before_the_list_came_is_kept(self):
        page = self.page()
        page.show_group(unread.SKIPPED)
        page._on_listing(("id_cae", unread.Listing(unread.arranged(self.places))))
        self.assertEqual(len(self.rows(page)), 3)

    def test_a_group_with_nothing_falls_back_to_all(self):
        page = self.page()
        page.show_group(unread.SKIPPED)
        page._on_listing(("id_cae", unread.Listing([self.place("secret", unread.STAGE_TOP)])))
        self.assertEqual((page.groups.current(), self.rows(page)), ("all", ["secret"]))
        self.assertFalse(page.groups.buttons[unread.SKIPPED].isEnabled())

    def test_where_most_of_them_are(self):
        many = [self.place(f"front/case{n}/locked") for n in range(9)] + [self.place(f"rear/r{n}/locked") for n in range(3)]
        many.append(self.place("tools/x"))
        page = self.page(many)
        self.assertEqual([button.text() for button in page.folders.buttons.values()], ["모든 폴더", "front 9", "rear 3"],
                         "한 곳뿐인 폴더는 세우지 않는다 - 표가 곧 답이다")
        page.folders.buttons["rear"].click()
        self.assertEqual(self.rows(page), [f"rear/r{n}/locked" for n in range(3)])
        self.assertIn("/proj/cae/rear", page.list_title())
        few = self.page(many[:4])
        self.assertIsNone(few.folders, "몇 곳뿐이면 표가 곧 답이다")

    def test_a_very_long_list_is_cut_and_says_so(self):
        from smvwp.gui import unread_page

        with patch.object(unread_page, "ROWS_SHOWN", 5):
            page = self.page([self.place(f"a/x{n:02d}") for n in range(9)])
            self.assertEqual(len(self.rows(page)), 5)
            self.assertIn("앞의 5줄만", page.note.text())
            self.assertEqual(page.band.value.text(), "못 읽은 곳 9", "수는 다 센다")

    def test_nothing_missing_says_so_and_shows_no_table(self):
        page = self.page([])
        self.assertEqual(page.band.value.text(), "모두 읽음")
        self.assertEqual(page.band.sub.text(), i18n.t("unread.band.nothing"))
        self.assertTrue(page.body.isHidden())

    def test_only_small_places_do_not_claim_that_all_was_read(self):
        """'모두 읽음' 바로 아래에 '못 읽은 작은 자리 1곳' 이면 어느 쪽이 맞나."""

        page = self.page([self.place("home/.cache", minor=True)])
        self.assertEqual(page.band.value.text(), "크게 빠진 곳 없음")
        self.assertIn("작은 자리 1곳", page.band.sub.text())
        self.assertEqual(self.page([self.place(".snapshot", unread.STAGE_SNAPSHOT)]).band.value.text(), "모두 읽음")

    def test_a_lap_measured_by_an_older_version_says_names_are_missing(self):
        page = self.page(self.places, whole=False, entrance=False)
        self.assertEqual(page.note.text(), i18n.t("unread.note.old"))
        self.assertFalse(page.note.isHidden())
        self.assertTrue(self.page(self.places).note.isHidden())
        self.assertIn(i18n.t("unread.note.first"), self.page(self.places, finished=False).note.text())
        self.assertIn(i18n.t("unread.note.entrance"), self.page(self.places, entrance=False).note.text())

    def test_an_account_never_measured_says_so(self):
        from smvwp.gui.unread_page import UnreadPage

        page = UnreadPage(inspect=lambda path: None)
        self.addCleanup(page.deleteLater)
        page.show_account(Path("."), self.account, None)
        self.assertTrue(page.band.isHidden() and page.body.isHidden())
        self.assertEqual(said(page), i18n.t("scan.no_baseline"))
        page.show_account(Path("."), None, None)
        self.assertEqual(said(page), i18n.t("scan.select_account"))

    def test_a_shut_folder_opens_the_terminal_where_it_sits(self):
        """못 여는 폴더에서는 터미널이 뜨지 않는다 - 그 폴더가 든 자리에서."""

        from smvwp.gui import path_actions

        page = self.page(self.places)
        by_name = {page.table.item(row, 0).text(): bool(page.table.item(row, 0).data(path_actions.IS_FILE_ROLE))
                   for row in range(page.table.rowCount())}
        self.assertEqual(by_name, {"secret": True, "work": True, "home/.cache": True, "run/scratch": False,
                                   "(계정 바로 아래)": False, ".snapshot": False})

    def test_long_paths_do_not_push_the_window_wide(self):
        page = self.page([self.place("/".join(["a_rather_long_folder_name"] * 20), unread.STAGE_INNER)])
        self.assertGreater(len(page.why.path.text()), 400)
        self.assertLess(page.minimumSizeHint().width(), 1000)

    def test_it_draws_in_both_modes(self):
        from smvwp.gui import paint_guard, theme

        with patch.object(paint_guard.logger, "error") as error:
            for mode in ("dark", "light"):
                theme.apply(self.app, mode)
                page = self.page(self.places)
                page.resize(1100, 640)
                self.assertFalse(page.grab().isNull())
        error.assert_not_called()


    def test_switching_to_dark_repaints_the_rows_and_the_chips(self):
        """표 글자색과 알약 색은 그릴 때 정해진다 - 다시 그리지 않으면 어두운 화면에 밝은 알약이 남는다."""

        from smvwp.gui import theme

        for places in (self.places, None):      # 목록이 온 쪽과 아직 안 온 쪽
            theme.use(theme.LIGHT)
            page = self.page(places)
            self.addCleanup(theme.use, theme.LIGHT)
            theme.use(theme.DARK)
            page.retheme()
            for chip in (page.why.reason_chip, page.why.stage_chip, page.why.entered_chip):
                chip.resize(chip.sizeHint())   # 보이지 않는 알약도 같은 색으로 그려지나
                inside = chip.grab().toImage().pixelColor(chip.width() // 2, 2)
                self.assertEqual(inside.name(), theme.CHIPS[chip.kind][0].lower())
            if places is not None:
                last = page.table.item(page.table.rowCount() - 1, 0)
                self.assertEqual(last.foreground().color().name(), theme.TEXT_FAINT.lower())


class ReadingTests(_PageCase):
    """목록은 이 쪽을 볼 때만, 작업 스레드에서 읽는다."""

    def setUp(self):
        super().setUp()
        from smvwp.gui import unread_page

        self.asked = []
        patcher = patch.object(unread_page.ListingReader, "start", lambda worker, *args: self.asked.append(args))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_it_reads_only_when_it_is_looked_at(self):
        page = self.page()
        self.assertEqual(self.asked, [])
        self.assertEqual(page.note.text(), i18n.t("unread.note.reading"))
        page.show()
        self.assertEqual([args[1].name for args in self.asked], ["cae"])
        page.hide()
        page.show()
        self.assertEqual(len(self.asked), 1, "그대로면 다시 읽지 않는다")
        page.show_account(Path("."), self.account, SimpleNamespace(last_completed_generation=2))
        self.assertEqual(len(self.asked), 2, "보는 사이 바퀴가 바뀌었다")
        page.hide()

    def test_a_list_of_the_account_chosen_before_is_dropped(self):
        page = self.page([self.place("secret")])
        other = SimpleNamespace(account_id="id_b", name="b", path="/proj/b")
        page.show_account(Path("."), other, SimpleNamespace(last_completed_generation=1))
        self.assertTrue(page.body.isHidden(), "다른 계정의 목록이 남아 있지 않다")
        page._on_listing(("id_cae", unread.Listing([self.place("secret")])))
        self.assertTrue(page.body.isHidden())

    def test_a_busy_database_keeps_the_list_and_tries_again(self):
        page = self.page([self.place("secret")])
        page.show()
        self.asked.clear()
        page._on_trouble("database is locked")
        self.assertEqual(self.rows(page), ["secret"])
        self.assertIn(i18n.t("unread.note.trouble"), page.note.text())
        self.assertTrue(page._retry.isActive())
        page._retry.stop()
        page._again()
        self.assertEqual(len(self.asked), 1)
        page._on_listing(("id_cae", unread.Listing([self.place("secret")])))
        self.assertNotIn(i18n.t("unread.note.trouble"), page.note.text())
        page.hide()

    def test_reading_the_same_list_again_keeps_the_chosen_row(self):
        places = [self.place("a"), self.place("b"), self.place("c")]
        page = self.page(places)
        page.table.selectRow(1)
        page._on_listing(("id_cae", unread.Listing(unread.arranged(places))))
        self.assertEqual((page.table.currentRow(), page.why.place().path), (1, "/proj/cae/b"))


class WhyTests(_PageCase):
    """고른 자리 - 왜, 무슨 뜻, 무엇이 빠졌고, 무엇을 하나."""

    def setUp(self):
        super().setUp()
        self.places = [self.place("secret", unread.STAGE_TOP),
                       self.place("run/a.dat", unread.STAGE_FILE, partial_read.IO)]

    def test_choosing_a_row_says_why_it_could_not_be_opened_and_what_that_means(self):
        """2026-12-20 사용자 "권한 없어 못 열어 본 프로젝트의 사유가 무엇인지 좀 더 잘? 무슨 의미인지도". 사유는
        '권한 없음' 한 마디, 할 일은 줄 툴팁에만 있었다."""

        from smvwp import access_why
        from smvwp.gui import paint_guard

        looked = []

        def inspect(path):
            looked.append(path)
            return access_why.Access(path=path, verdict=access_why.VERDICT_NO_BOTH, mode=0o750, bits="rwxr-x---",
                                     owner="kim", group="proj_a", user="jioh", who=access_why.WHO_OTHER)

        page = self.page(self.places, inspect=inspect)
        self.assertEqual(page.table.currentRow(), 0, "첫 줄을 골라 둔다 - 까닭이 바로 보이게")
        why = page.why
        self.assertEqual(looked, ["/proj/cae/secret"], "권한 없음인 자리만 stat 한다 (안은 읽지 않는다)")
        self.assertEqual((why.reason_chip.text(), why.stage_chip.text(), why.entered_chip.text()),
                         ("권한 없음", "맨 위 폴더", "못 들어감"))
        self.assertIn("계정 바로 아래 폴더를 열지 못했습니다", why.meaning.text())
        self.assertFalse(why.boxes.isHidden())
        self.assertEqual((why.boxes.who(), why.boxes.bits()), (access_why.WHO_OTHER, "rwxr-x---"))
        self.assertIn("jioh", why.verdict.text())
        self.assertIn("'남'", why.verdict.text())
        self.assertIn("kim", why.todo.text(), "주인에게 받으라고")
        self.assertIn("proj_a", why.todo.text())
        self.assertIn("그대로 두어도", why.todo.text(), "폴더 하나를 스캔에서 빼는 설정은 없다")
        self.assertIn("주인별", why.lost.text())
        self.assertEqual(why.look.text(), "ls -ld /proj/cae/secret")
        with patch.object(paint_guard.logger, "error") as error:
            page.grab()
        error.assert_not_called()

        # 둘째 줄 (파일 · 입출력 오류) - 권한 그림 대신 그 사유의 할 일. 칸의 높이는 그대로 (표가 들썩이지 않게)
        page.resize(1200, 700)
        height = why.middle.sizeHint().height()
        page.table.selectRow(1)
        self.assertEqual(looked, ["/proj/cae/secret"])
        self.assertTrue(why.boxes.isHidden())
        self.assertEqual(why.reason_chip.text(), "입출력 오류")
        self.assertIn("저장 장치", why.todo.text())
        self.assertGreaterEqual(why.middle.minimumHeight(), why.boxes.height())
        self.assertLessEqual(why.middle.sizeHint().height(), height)

    def test_the_permission_is_read_off_the_window_thread(self):
        """실제 창은 stat 을 작업 스레드에서 (NFS 가 느려도 창이 서지 않게) - 오는 동안 '읽는 중', 온 뒤 칸 그림."""

        from smvwp import access_why
        from smvwp.gui import unread_page

        held = []
        with patch.object(unread_page.AccessLookup, "start", lambda worker, *args: held.append((worker, args))), \
                patch.object(access_why, "inspect", lambda path: access_why.Access(
                    path=path, verdict=access_why.VERDICT_NO_READ, mode=0o711, bits="rwx--x--x", owner="kim",
                    group="proj_a", user="jioh", who=access_why.WHO_OTHER)):
            page = self.page(self.places, inspect=None)
            self.assertIn("읽는 중", page.why.verdict.text())
            self.assertTrue(page.why.boxes.isHidden())
            worker, args = held[0]
            worker._run(*args)
        self.assertIn("목록 읽기(r)", page.why.verdict.text())
        self.assertFalse(page.why.boxes.isHidden())
        page.table.selectRow(1)
        page.table.selectRow(0)
        self.assertEqual(len(held), 1, "한 번 읽은 자리는 기억한다")

    def test_a_name_that_is_not_utf8_is_asked_about_as_it_really_is(self):
        """DB 의 이름은 저장하려고 바꿔 적은 것이라 그대로 물으면 '없음' 이다."""

        from smvwp import access_why
        from smvwp.gui.unread_page import AccessLookup

        real = "/proj/cae/" + b"\xc7\xd1".decode("utf-8", "surrogateescape")
        with patch.object(access_why, "inspect", side_effect=lambda path: path):
            stored, asked = AccessLookup()._work(raw_names.stored(real))
        self.assertEqual((stored, asked), (raw_names.stored(real), real))

    def test_a_folder_that_opens_now_says_so(self):
        from smvwp import access_why

        page = self.page(self.places, inspect=lambda path: access_why.Access(
            path=path, verdict=access_why.VERDICT_OPEN_NOW, mode=0o755, bits="rwxr-xr-x", owner="kim",
            group="proj_a", user="jioh", who=access_why.WHO_OTHER))
        self.assertIn("지금", page.why.verdict.text())
        self.assertIn("jioh", page.why.verdict.text())

    def test_a_refresh_asks_about_the_permission_again(self):
        """주인에게 부탁해 권한을 받고 새로고침 - 창을 다시 켜야 '지금은 열린다' 가 보이면 안 된다."""

        from smvwp import access_why
        from smvwp.gui import unread_page

        verdicts = [access_why.VERDICT_NO_BOTH, access_why.VERDICT_OPEN_NOW]
        page = self.page(self.places, inspect=lambda path: access_why.Access(
            path=path, verdict=verdicts.pop(0) if len(verdicts) > 1 else verdicts[0], mode=0o750, bits="rwxr-x---",
            owner="kim", group="proj_a", user="jioh", who=access_why.WHO_OTHER))
        before = page.why.verdict.text()
        with patch.object(unread_page.ListingReader, "start", lambda worker, *args: worker.finished.emit(
                ("id_cae", unread.Listing(unread.arranged(self.places))))):
            page.show()
            page.look_again()
            page.hide()
        self.assertNotEqual(page.why.verdict.text(), before)
        self.assertEqual(page.why.verdict.text(), i18n.t("unread.perm.verdict.open_now", user="jioh", who="남", owner="kim",
                                                         group="proj_a", blocked=""))

    def test_what_was_left_out_says_what_to_do_about_it(self):
        accounts = [SimpleNamespace(name="work2", path="/vol2/work")]
        page = self.page([self.place("w", unread.STAGE_LINK, note="/vol2/work/run"),
                          self.place("x", unread.STAGE_LINK, note="/vol9/else"),
                          self.place("2024", unread.STAGE_OUTSIDE)], accounts=accounts)
        self.assertIn("work2 계정에서 잽니다", page.why.todo.text())
        self.assertIn("→ /vol2/work/run", page.why.path.text())
        page.table.selectRow(1)
        self.assertIn("계정으로 등록", page.why.todo.text())
        page.table.selectRow(2)
        self.assertIn("담기는 위치", page.why.todo.text())

    def test_the_command_to_look_only_reads(self):
        from smvwp.gui.unread_page import look_command

        self.assertEqual(look_command(self.place("a b", unread.STAGE_INNER)), "ls -ld '/proj/cae/a b'")
        self.assertTrue(look_command(self.place("", unread.STAGE_LOOSE)).startswith("ls -lhS /proj/cae |"))
        # UTF-8 이 아닌 이름의 바이트는 붙여 넣을 수 없다 - 아무 글자 하나(?) 로
        raw = raw_names.stored(b"\xc7\xd1 x".decode("utf-8", "surrogateescape"))
        self.assertEqual(look_command(self.place(raw)), "ls -ld /proj/cae/??' x'")

    def test_an_odd_failure_shows_the_words_the_scan_left(self):
        page = self.page([self.place("odd", unread.STAGE_FAILED, partial_read.OTHER, detail="database is locked")])
        self.assertIn("database is locked", page.why.verdict.text())
        self.assertFalse(page.why.verdict.isHidden())


class SummaryButtonTests(unittest.TestCase):
    """요약의 '못 읽은 곳 N' · '뺀 곳 N' - 있을 때만, 누르면 그 쪽의 그 묶음."""

    def setUp(self):
        from smvwp.gui.summary_page import SummaryPage
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")
        self.page = SummaryPage()
        self.addCleanup(self.page.deleteLater)
        self.chosen = []
        self.page.unread_chosen.connect(self.chosen.append)

    def test_nothing_missing_shows_no_button(self):
        self.page.show_unread(unread.Tally())
        self.assertTrue(self.page.unread_button.isHidden() and self.page.skipped_button.isHidden())

    def test_real_misses_are_counted_and_the_small_ones_are_mentioned(self):
        self.page.show_unread(unread.Tally(unread=2, minor=1, skipped=4))
        button = self.page.unread_button
        self.assertEqual((button.text(), button.property("tone")), ("못 읽은 곳 2", "warn"))
        self.assertIn(i18n.t("unread.minor_count", count=1), button.toolTip())
        self.assertEqual(self.page.skipped_button.text(), "뺀 곳 4")
        button.click()
        self.page.skipped_button.click()
        self.assertEqual(self.chosen, [unread.UNREAD, unread.SKIPPED])

    def test_thousands_are_easy_to_read(self):
        from smvwp.gui.page_parts import missing_chips

        self.page.show_unread(unread.Tally(unread=1234, minor=5678, skipped=2345))
        self.assertEqual((self.page.unread_button.text(), self.page.skipped_button.text()),
                         ("못 읽은 곳 1,234", "뺀 곳 2,345"))
        self.assertIn("5,678", self.page.unread_button.toolTip())
        entry = SimpleNamespace(left_out={"unread": 1234}, failed_count=0, partial_paths=[])
        (text, _kind, _tip), = missing_chips(entry, SimpleNamespace(path="/data/eda"))
        self.assertEqual(text, "못 읽은 곳 1,234")

    def test_only_small_places_make_a_quiet_reference_button(self):
        """2026-12-21 사용자 "1GB 미만이면 그냥 참고 차원으로"."""

        self.page.show_unread(unread.Tally(minor=2))
        button = self.page.unread_button
        self.assertFalse(button.isHidden())
        self.assertEqual((button.text(), button.property("tone")), (i18n.t("unread.button_minor", count=2), "quiet"))
        self.assertTrue(self.page.skipped_button.isHidden())
        button.click()
        self.assertEqual(self.chosen, [unread.MINOR])


class OverviewCellTests(unittest.TestCase):
    """현황 계정 표의 '못 읽은 곳' 칸."""

    def _cell(self, tally):
        from smvwp.gui.overview_page import COL_UNREAD, OverviewPage
        from smvwp.gui.overview_widgets import Chip
        from tests.test_gui_smoke import _app

        _app()
        i18n.set_language("ko")
        page = OverviewPage()
        self.addCleanup(page.deleteLater)
        page.table.setRowCount(1)
        page._show_missing(0, tally)
        cell = page.table.cellWidget(0, COL_UNREAD)
        return cell.findChild(Chip).text(), cell.toolTip()

    def test_small_places_only_are_not_called_all_read(self):
        self.assertEqual(self._cell(unread.Tally(minor=3))[0], "참고 3")
        self.assertEqual(self._cell(unread.Tally(unread=1200, minor=3))[0], "1,200곳")
        self.assertEqual(self._cell(unread.Tally(skipped=2))[0], "모두 읽음")

    def test_a_lap_of_an_old_version_says_its_names_are_not_all_there(self):
        self.assertNotIn(i18n.t("unread.note.old"), self._cell(unread.Tally())[1])
        self.assertIn(i18n.t("unread.note.old"), self._cell(unread.Tally(whole=False))[1])


if __name__ == "__main__":
    unittest.main()
