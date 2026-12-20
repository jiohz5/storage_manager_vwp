"""못 연 자리의 권한 (`access_why`, 2026-12-20) - 누구 것이고, 이 사용자는 주인 · 그룹 · 남 어느 칸이라 무엇이 막혔나.

사용자: "권한 없어 못 열어 본 프로젝트의 사유가 무엇인지 좀 더 잘? 무슨 의미인지도". '못 읽은 곳' 창은 사유를
`권한 없음` 한 마디로만 보였다.
"""

from __future__ import annotations

import stat
import unittest
from types import SimpleNamespace

from smvwp import access_why

OWNER, GROUP, OTHER_UID, OTHER_GID = 1001, 2001, 1002, 3000


def _fake(table):
    """`{경로: (모드, uid, gid) 또는 예외}` 로 stat 흉내."""

    def fake_stat(path):
        value = table.get(path)
        if value is None:
            raise FileNotFoundError(path)
        if isinstance(value, BaseException):
            raise value
        mode, uid, gid = value
        return SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid)

    return fake_stat


def _look(table, path, uid=OTHER_UID, gids=(OTHER_GID,)):
    return access_why.inspect(path, stat=_fake(table), me=(uid, list(gids), "jioh"),
                              owner_name=lambda uid: {OWNER: "kim"}.get(uid, str(uid)),
                              group_name=lambda gid: {GROUP: "proj_a"}.get(gid, str(gid)))


DIR = stat.S_IFDIR
FILE = stat.S_IFREG


class InspectTests(unittest.TestCase):
    def test_a_closed_folder_says_whose_it_is_and_what_the_other_box_lacks(self):
        access = _look({"/proj/a/secret": (DIR | 0o750, OWNER, GROUP)}, "/proj/a/secret")
        self.assertEqual((access.owner, access.group, access.bits), ("kim", "proj_a", "rwxr-x---"))
        self.assertEqual(access.who, access_why.WHO_OTHER)
        self.assertEqual(access.allowed(access.who), "---")
        self.assertEqual(access.verdict, access_why.VERDICT_NO_BOTH)

    def test_being_in_the_group_opens_it(self):
        access = _look({"/p": (DIR | 0o750, OWNER, GROUP)}, "/p", gids=(OTHER_GID, GROUP))
        self.assertEqual((access.who, access.verdict), (access_why.WHO_GROUP, access_why.VERDICT_OPEN_NOW))

    def test_enter_without_read_and_read_without_enter(self):
        self.assertEqual(_look({"/p": (DIR | 0o711, OWNER, GROUP)}, "/p").verdict, access_why.VERDICT_NO_READ)
        self.assertEqual(_look({"/p": (DIR | 0o744, OWNER, GROUP)}, "/p").verdict, access_why.VERDICT_NO_ENTER)

    def test_a_file_without_read(self):
        access = _look({"/p/a.dat": (FILE | 0o640, OWNER, GROUP)}, "/p/a.dat")
        self.assertFalse(access.is_dir)
        self.assertEqual(access.verdict, access_why.VERDICT_FILE)

    def test_the_owner_box_is_judged_first(self):
        access = _look({"/p": (DIR | 0o077, OWNER, GROUP)}, "/p", uid=OWNER, gids=(GROUP,))
        self.assertEqual((access.who, access.verdict), (access_why.WHO_OWNER, access_why.VERDICT_NO_BOTH),
                         "유닉스는 맞는 첫 칸 하나만 본다 - 주인이면 그룹 · 남 칸이 열려 있어도 막힌다")

    def test_a_blocked_way_points_at_the_folder_that_blocks(self):
        table = {"/proj/a/secret/deep": PermissionError(13, "Permission denied"),
                 "/proj/a/secret": (DIR | 0o700, OWNER, GROUP)}
        access = _look(table, "/proj/a/secret/deep")
        self.assertEqual(access.verdict, access_why.VERDICT_PARENT)
        self.assertEqual(access.blocked_at, "/proj/a/secret")
        self.assertEqual((access.owner, access.bits), ("kim", "rwx------"), "막은 폴더의 주인 · 권한")

    def test_gone_unknown_and_root(self):
        self.assertEqual(_look({}, "/p").verdict, access_why.VERDICT_GONE)
        self.assertEqual(access_why.inspect("/p", stat=_fake({}), me=(None, [], "")).verdict,
                         access_why.VERDICT_UNKNOWN)
        self.assertEqual(_look({"/p": (DIR | 0o700, OWNER, GROUP)}, "/p", uid=0).verdict,
                         access_why.VERDICT_OPEN_NOW)

    def test_bits_are_the_ls_letters(self):
        self.assertEqual(access_why.bits(0o755), "rwxr-xr-x")
        self.assertEqual(access_why.bits(0o640), "rw-r-----")


class WordingTests(unittest.TestCase):
    def test_every_verdict_and_box_has_words_in_both_languages(self):
        from smvwp import i18n

        keys = [f"unread.perm.verdict.{verdict}" for verdict in access_why.VERDICTS]
        keys += [f"unread.perm.{who}" for who in (access_why.WHO_OWNER, access_why.WHO_GROUP, access_why.WHO_OTHER)]
        try:
            for language in ("ko", "en"):
                i18n.set_language(language)
                for key in keys:
                    self.assertNotEqual(i18n.t(key, user="u", who="w", owner="o", group="g", blocked="/b"), key)
        finally:
            i18n.set_language("ko")


if __name__ == "__main__":
    unittest.main()
