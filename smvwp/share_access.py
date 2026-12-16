"""데이터 폴더를 남도 열 수 있나 - 공용으로 쓸 때의 권한 (2026-12-16).

사용자 "공용으로 쓰게 하려는데 config.json 의 권한 문제가 있었던 것 같아 - 데이터 폴더 자체를
744 로 해서 그런 건지". 그렇다. **폴더는 r 만으로는 안의 파일을 못 연다** - r 은 이름 목록,
x 가 들어가기다. 744 (rwxr--r--) 폴더면 남은 `ls` 로 config.json 이름은 보지만 열지는 못한다.
파이썬 3.12 의 `Path.exists` 는 그때 PermissionError 를 그대로 던져, 남의 창이 '시작 실패'
도 아닌 파이썬 오류로 멈췄다.

- 남이 띄울 때 (`entry_problem`): 데이터 폴더까지 가는 길에서 처음 막힌 폴더와 그 권한,
  관리자에게 보낼 한 줄 (`chmod -R o+rX …`).
- 관리자가 띄울 때 (`others_problems`): 남이 못 들어가는 폴더 · 못 읽는 파일 수와 고칠 명령 -
  남이 부딪히기 전에 본다. 이 도구는 권한을 스스로 바꾸지 않는다 (누가 볼지는 관리자가 정한다).

권한 비트는 포직스에서만 뜻이 있다 - 윈도에서는 늘 '문제 없음'."""

from __future__ import annotations

import os
import stat as stat_module
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

# 남이 읽어야 하는 파일 - 설정, DB, 창이 먼저 읽는 결과 파일.
READ_SUFFIXES = (".json", ".db", ".jsonl", ".log")
# 데이터 폴더 안을 볼 때 내려가는 깊이와 볼 항목 수 상한 (이름 목록 조각이 많을 수 있다).
WALK_DEPTH = 2
WALK_LIMIT = 4000


def _is_posix() -> bool:
    return os.name == "posix"


def mode_text(mode: int) -> str:
    """'744 (rwxr--r--)'."""

    bits = stat_module.S_IMODE(mode)
    return f"{bits:03o} ({stat_module.filemode(mode)[1:]})"


def _owner(info) -> str:
    try:
        import pwd

        return pwd.getpwuid(info.st_uid).pw_name
    except (ImportError, KeyError, OSError):
        return str(getattr(info, "st_uid", ""))


def _chain(data_dir: Path) -> List[Path]:
    """`/` 에서 데이터 폴더까지 (위에서 아래로)."""

    path = Path(os.path.abspath(str(data_dir)))
    return list(reversed([path, *path.parents]))


def fix_command(data_dir: Path, parents: List[str] = ()) -> str:
    """관리자가 칠 한 줄 - 위 폴더는 들어가기(x)만, 데이터 폴더 안은 읽기 + 폴더 들어가기 (`X`)."""

    parts = []
    if parents:
        parts.append("chmod o+x " + " ".join(parents))
    parts.append(f"chmod -R o+rX {data_dir}")
    return " ; ".join(parts)


def entry_problem(data_dir: Path, access: Callable = os.access, stat: Callable = os.stat,
                  posix: Optional[bool] = None) -> Optional[str]:
    """이 사용자가 데이터 폴더의 설정을 못 여는 까닭 - 들어갈 수 있으면 None.

    `/` 부터 데이터 폴더까지 내려가며 처음으로 들어갈 수 없는(x 없음) 폴더를 짚는다. 다 들어갈
    수 있는데 config.json 을 못 읽으면 그 파일을 짚는다."""

    if not (_is_posix() if posix is None else posix):
        return None
    data_dir = Path(data_dir)
    for folder in _chain(data_dir):
        if access(str(folder), os.X_OK):
            continue
        try:
            info = stat(str(folder))
            mode, owner = mode_text(info.st_mode), _owner(info)
        except OSError:
            mode, owner = "?", "?"
        parents = [str(folder)] if folder != Path(os.path.abspath(str(data_dir))) else []
        return (f"{folder} 에 들어갈 권한이 없습니다 (권한 {mode} · 주인 {owner}). 폴더는 r 만으로는 "
                f"안의 파일을 못 엽니다 - 다른 사용자에게 x 가 있어야 합니다 (744 -> 755). "
                f"관리자에게: {fix_command(data_dir, parents)}")
    config = data_dir / "config.json"
    try:
        info = stat(str(config))
    except FileNotFoundError:
        return None
    except OSError:
        info = None
    if not access(str(config), os.R_OK):
        mode = mode_text(info.st_mode) if info is not None else "?"
        owner = _owner(info) if info is not None else "?"
        return (f"{config} 를 읽을 권한이 없습니다 (권한 {mode} · 주인 {owner}). "
                f"관리자에게: {fix_command(data_dir)}")
    return None


@dataclass
class Shares:
    """남(others)이 못 들어가는 폴더 · 못 읽는 파일."""

    data_dir: str
    parents: List[str] = field(default_factory=list)   # 데이터 폴더 위에서 x 가 없는 폴더
    dirs: List[str] = field(default_factory=list)      # 데이터 폴더와 그 안에서 x 가 없는 폴더
    files: List[str] = field(default_factory=list)     # 안에서 r 이 없는 파일
    group_only: bool = False                           # 그룹에는 열려 있다 (같은 그룹 사람은 연다)
    umask: Optional[int] = None                        # 새 파일도 남이 못 읽게 하는 umask 면 그 값
    first_mode: str = ""                               # 처음 막힌 곳의 권한 ('744 (rwxr--r--)')

    @property
    def ok(self) -> bool:
        return not (self.parents or self.dirs or self.files or self.umask is not None)

    def summary(self) -> str:
        """'폴더 1 · 파일 12 못 엶 (데이터 폴더 744 (rwxr--r--))' - 터미널 한 줄과 점검 칸."""

        parts = []
        if self.parents or self.dirs:
            parts.append(f"폴더 {len(self.parents) + len(self.dirs)}")
        if self.files:
            parts.append(f"파일 {len(self.files)}")
        said = " · ".join(parts) + " 못 엶" if parts else ""
        if self.first_mode:
            said += f" (처음 막힌 곳 {self.first_mode})"
        if self.group_only:
            said += " - 같은 그룹은 엶"
        if self.umask is not None:
            said += ("; " if said else "") + f"umask {self.umask:03o} 라 새 파일도 남이 못 읽음"
        return said

    def fix(self) -> str:
        line = fix_command(Path(self.data_dir), self.parents) if (self.parents or self.dirs or self.files) else ""
        if self.umask is not None:
            line += (" ; " if line else "") + "run.csh · cron 을 띄우는 셸에 umask 022"
        return line


def others_problems(data_dir: Path, stat: Callable = os.stat, umask: Optional[int] = None,
                    posix: Optional[bool] = None) -> Shares:
    """다른 사용자(others 비트)가 이 데이터 폴더를 못 여는 곳.

    위 폴더는 x 만, 데이터 폴더와 그 안 폴더는 x, 그 안의 설정 · DB · 결과 파일은 r 을 본다
    (`WALK_DEPTH` 까지, `WALK_LIMIT` 항목까지). `umask` 를 주지 않으면 이 프로세스의 것."""

    data_dir = Path(os.path.abspath(str(data_dir)))
    found = Shares(data_dir=str(data_dir))
    if not (_is_posix() if posix is None else posix):
        return found
    if umask is None:
        umask = os.umask(0o022)
        os.umask(umask)
    if umask & 0o004:
        found.umask = umask
    groups_open = True

    def note(path: str, mode: int, bucket: List[str], need: int) -> None:
        nonlocal groups_open
        bucket.append(path)
        if not found.first_mode:
            found.first_mode = mode_text(mode)
        if not mode & (need << 3):
            groups_open = False

    for folder in _chain(data_dir)[:-1]:
        try:
            mode = stat(str(folder)).st_mode
        except OSError:
            continue
        if not mode & 0o001:
            note(str(folder), mode, found.parents, 0o001)
    seen = 0

    def walk(folder: Path, depth: int) -> None:
        nonlocal seen
        try:
            mode = stat(str(folder)).st_mode
        except OSError:
            return
        if not mode & 0o001:
            note(str(folder), mode, found.dirs, 0o001)
        if depth >= WALK_DEPTH:
            return
        try:
            entries = sorted(os.scandir(str(folder)), key=lambda entry: entry.name)
        except OSError:
            return
        for entry in entries:
            seen += 1
            if seen > WALK_LIMIT:
                return
            try:
                if entry.is_dir(follow_symlinks=False):
                    walk(Path(entry.path), depth + 1)
                    continue
            except OSError:
                continue
            if not entry.name.endswith(READ_SUFFIXES) or entry.name.startswith("."):
                continue
            try:
                mode = stat(entry.path).st_mode
            except OSError:
                continue
            if not mode & 0o004:
                note(entry.path, mode, found.files, 0o004)

    walk(data_dir, 0)
    found.group_only = bool(found.parents or found.dirs or found.files) and groups_open
    return found
