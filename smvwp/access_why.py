"""못 연 자리의 권한 - 누구 것이고 누구에게 무엇이 열려 있어, 왜 못 열었나 (Qt 없음, 읽기만).

2026-12-20 사용자 "권한 없어 못 열어 본 프로젝트의 사유가 무엇인지 좀 더 잘? 무슨 의미인지도". '못 읽은 곳'
창은 사유를 `권한 없음` 한 마디로만 보였다. 그 자리를 `stat` 해서 (폴더 안을 읽지 않는다 - 스토리지에 쓰지도
않는다) 주인 · 그룹 · 권한 아홉 글자와, 이 창의 사용자가 셋 가운데 어느 칸에 들어 무엇이 막혔는지를 낸다.

- `stat` 자체가 막히면 (위 폴더에 들어가기 `x` 가 없음) 위로 올라가며 처음 열리는 자리를 찾아 그 아래 칸이
  막은 곳이라고 본다 (`blocked_at`).
- 판단은 이 창의 사용자 (`os.geteuid` · `os.getgroups`) 로 한다. 스캔은 cron 을 건 계정으로 돈다 - 같은
  사람이면 그대로 그 까닭이고, 이 창에서는 열리면 '지금은 열림' (권한이 바뀌었거나 스캔 계정이 다름).
"""

from __future__ import annotations

import os
import stat as stat_module
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

# 칸 - 이 사용자가 주인 · 그룹 · 남 가운데 어디로 판단되나 (유닉스는 첫 맞는 칸 하나만 본다)
WHO_OWNER = "owner"
WHO_GROUP = "group"
WHO_OTHER = "other"
WHO_ROOT = "root"

# 판정
VERDICT_NO_READ = "no_read"         # 들어가기(x)는 되는데 목록 읽기(r)가 없음 - 안의 이름을 못 봄
VERDICT_NO_ENTER = "no_enter"       # 읽기(r)는 되는데 들어가기(x)가 없음 - 이름만 보이고 크기 · 날짜를 못 봄
VERDICT_NO_BOTH = "no_both"         # 둘 다 없음 - 폴더가 통째로 닫힘
VERDICT_FILE = "no_file"            # 파일인데 읽기(r)가 없음 - 크기는 대개 보이나 내용을 못 읽음
VERDICT_PARENT = "parent"           # 이 자리까지 가는 길(위 폴더)이 막힘 - `blocked_at`
VERDICT_OPEN_NOW = "open_now"       # 지금 이 창의 사용자는 열 수 있음
VERDICT_GONE = "gone"               # 없어짐
VERDICT_UNKNOWN = "unknown"         # 못 알아봄 (윈도 · 오류)
VERDICTS = (VERDICT_NO_BOTH, VERDICT_NO_READ, VERDICT_NO_ENTER, VERDICT_FILE, VERDICT_PARENT,
            VERDICT_OPEN_NOW, VERDICT_GONE, VERDICT_UNKNOWN)


@dataclass
class Access:
    path: str
    verdict: str = VERDICT_UNKNOWN
    is_dir: bool = True
    mode: int = 0                   # 권한 비트 (`st_mode & 0o777`)
    owner: str = ""
    group: str = ""
    user: str = ""                  # 판단한 사용자 (이 창)
    who: str = ""                   # WHO_*
    blocked_at: str = ""            # VERDICT_PARENT 이면 막은 자리 (이 사용자가 들어가지 못한 위 폴더)
    error: str = ""
    bits: str = field(default="")   # 'rwxr-x---'

    def allowed(self, who: str) -> str:
        """그 칸의 세 글자 - 'r-x' 처럼."""

        index = {WHO_OWNER: 0, WHO_GROUP: 1, WHO_OTHER: 2}.get(who)
        if index is None or not self.bits:
            return ""
        return self.bits[index * 3:index * 3 + 3]


def bits(mode: int) -> str:
    """권한 아홉 글자 - `ls -l` 의 그것 (특수 비트는 뺀다)."""

    out = []
    for shift in (6, 3, 0):
        part = (mode >> shift) & 7
        out.append(("r" if part & 4 else "-") + ("w" if part & 2 else "-") + ("x" if part & 1 else "-"))
    return "".join(out)


def _name(table, number: int, field_name: str) -> str:
    if table is None:
        return str(number)
    try:
        return getattr(table(number), field_name)
    except (KeyError, OverflowError):
        return str(number)


def _owner_name(uid: int) -> str:
    try:
        import pwd
    except ImportError:  # pragma: no cover - 윈도
        return str(uid)
    return _name(pwd.getpwuid, uid, "pw_name")


def _group_name(gid: int) -> str:
    try:
        import grp
    except ImportError:  # pragma: no cover - 윈도
        return str(gid)
    return _name(grp.getgrgid, gid, "gr_name")


def who_of(uid: int, gids: Sequence[int], st_uid: int, st_gid: int) -> str:
    if uid == 0:
        return WHO_ROOT
    if uid == st_uid:
        return WHO_OWNER
    if st_gid in gids:
        return WHO_GROUP
    return WHO_OTHER


def _judge(is_dir: bool, triple: str) -> str:
    can_read, can_enter = triple[:1] == "r", triple[2:3] == "x"
    if not is_dir:
        return VERDICT_OPEN_NOW if can_read else VERDICT_FILE
    if can_read and can_enter:
        return VERDICT_OPEN_NOW
    if not can_read and not can_enter:
        return VERDICT_NO_BOTH
    return VERDICT_NO_READ if not can_read else VERDICT_NO_ENTER


def _me() -> "tuple[Optional[int], Sequence[int], str]":
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:  # pragma: no cover - 윈도
        return None, (), ""
    uid = geteuid()
    try:
        gids = set(os.getgroups()) | {os.getegid()}
    except OSError:  # pragma: no cover
        gids = {os.getegid()}
    return uid, sorted(gids), _owner_name(uid)


def inspect(path: str, stat: Callable = os.stat, me: Optional[tuple] = None,
            owner_name: Callable[[int], str] = _owner_name,
            group_name: Callable[[int], str] = _group_name) -> Access:
    """그 자리를 `stat` 해 권한을 읽는다 - 안을 읽지 않는다. `me` 는 `(uid, gids, 이름)` (시험이 넣는다)."""

    uid, gids, user = me if me is not None else _me()
    access = Access(path=path, user=user)
    if uid is None:
        access.error = "no uid"
        return access
    target = path.rstrip("/") or "/"
    probe = target
    while True:
        try:
            info = stat(probe)
            break
        except FileNotFoundError:
            if probe == target:
                access.verdict = VERDICT_GONE
                return access
            access.error = "gone above"
            return access
        except PermissionError as exc:
            parent = probe.rpartition("/")[0] or "/"
            if parent == probe:
                access.error = str(exc)
                return access
            probe = parent
        except OSError as exc:
            access.error = f"{type(exc).__name__}: {exc}"
            return access
    access.is_dir = stat_module.S_ISDIR(info.st_mode)
    access.mode = info.st_mode & 0o777
    access.bits = bits(access.mode)
    access.owner = owner_name(info.st_uid)
    access.group = group_name(info.st_gid)
    access.who = who_of(uid, gids, info.st_uid, info.st_gid)
    if probe != target:
        # 위 폴더 `probe` 까지는 보이고 그 아래를 stat 하지 못했다 - probe 에 들어가기(x)가 없다
        access.verdict = VERDICT_PARENT
        access.blocked_at = probe
        return access
    if access.who == WHO_ROOT:
        access.verdict = VERDICT_OPEN_NOW
        return access
    access.verdict = _judge(access.is_dir, access.allowed(access.who))
    return access
