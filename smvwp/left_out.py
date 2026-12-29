"""합계에 들지 않은 곳 - 못 읽은 폴더 · 파일과, 규칙으로 뺀 폴더 · 링크 · 담기는 위치 밖 · 낱개 파일 (Qt 없음).

## 왜 (2026-12-29)

사용자: "어디를 못 읽었는지도 좀 잘 보여 줘. 다 돌았는데 제외한 dir 이 뭔지 좀". 그때까지 스캔이 남긴 것은 폴더마다
보기 다섯 곳과 수뿐이었다. 큰 폴더를 15분에 못 끝내 나눠 재면 먼저 끝난 아래 폴더에서 못 읽은 곳은 통째로 버렸고,
스냅샷 · 링크 · 담기는 위치 밖은 뺐다는 말이 아무 데도 없었다.

이제 순회(`walker`)가 만난 자리에서, 그리고 바퀴를 깔 때 계정 입구에서(`survey`) 한 줄씩 남긴다
(`scan_store.left_rows`). 화면과 보고서는 그것을 `unread` 로 읽는다.

파일서버에 더 묻지 않는다 - 못 연 폴더의 주인 · 권한은 순회가 이미 한 stat 의 것이다. 더 묻는 것은 바퀴마다 한 번, 계정
바로 아래뿐이다."""

from __future__ import annotations

import logging
import os
import threading
from collections import Counter
from typing import Callable, Iterable, List, NamedTuple, Optional, Sequence

from . import answers, partial_read, snapshots

logger = logging.getLogger(__name__)

# 못 읽은 것
DIR = "dir"              # 열지 못한 폴더 - 그 아래를 다 잃는다
FILE = "file"            # 폴더는 열었는데 그 안 파일들의 정보를 못 읽음 (`count` 개, 폴더마다 한 줄)
MORE = "more"            # 이 폴더 아래에 `count` 곳 더 - 상한을 넘어 이름은 남기지 않았다
# 규칙으로 뺀 것
SNAPSHOT = "snapshot"    # 스냅샷 폴더 (`snapshots`)
LINK = "link"            # 계정 바로 아래에 링크로 건 폴더 - 따라가지 않는다 (`note` = 가리키는 곳)
OUTSIDE = "outside"      # 백업 계정의 담기는 위치 밖
LOOSE = "loose"          # 재는 단위(폴더)에 안 든 낱개 파일 `count` 개 - 계정 바로 아래, 나눠 잰 폴더 바로 아래
MORE_SKIPPED = "more_skipped"      # 이 폴더 아래에 뺀 곳 `count` 곳 더 (이름은 남기지 않았다)
# 이 판이 깐 바퀴라는 표시 (경로 없는 한 줄) - 없으면 이름이 다 남은 바퀴가 아니다. `reason` 이 `UNSEEN` 이면 계정 입구를
# 살피지 못했다.
START = "start"
UNSEEN = "unseen"

UNREAD = (DIR, FILE, MORE)
SKIPPED = (SNAPSHOT, LINK, OUTSIDE, LOOSE, MORE_SKIPPED)
# 재다 만난 것이 아니라 바퀴를 깔 때 적은 것 - 폴더를 다시 재도 그대로다
ENTRANCE = (START, LINK, OUTSIDE)

# 순회 하나(폴더 하나)와 계정 하나(한 바퀴)가 이름으로 남기는 수. 넘친 것은 수만 (`MORE`) - 권한 없는 폴더가 수십만인
# 계정이 밤마다 DB 를 그만큼 불리지 않게. 뺀 곳(스냅샷이 폴더마다 보이는 저장소)이 못 읽은 곳의 몫을 먹지 않게 따로 센다.
KEPT_PER_WALK = {DIR: 500, FILE: 100, SNAPSHOT: 50}
KEPT_PER_ACCOUNT = 5000
SKIPPED_PER_ACCOUNT = 500
# 계정 입구에서 이름으로 남기는 수 (링크 · 담기는 위치 밖 폴더 따로), 들여다보는 링크 수, 크기를 묻는 낱개 파일 수
KEPT_AT_ENTRANCE = 200
LINKS_ASKED = 2000
LOOSE_ASKED = 20000
# 링크가 폴더를 가리키나 물어보고 기다리는 한도 (초) - 가리키는 볼륨이 답이 없을 수 있다
LINK_SECONDS = 5.0


class Row(NamedTuple):
    """합계에 들지 않은 자리 하나."""

    kind: str
    path: str
    reason: str = ""                  # `partial_read.REASONS` (못 읽은 것만)
    count: int = 0                    # 파일 수 (FILE · LOOSE) · 이름을 안 남긴 수 (MORE · MORE_SKIPPED)
    size_kb: Optional[int] = None     # LOOSE
    uid: Optional[int] = None
    mode: Optional[int] = None        # `st_mode`
    note: str = ""                    # 링크가 가리키는 곳 · 못 읽은 파일 이름 하나


def _over_kind(kind: str) -> str:
    return MORE if kind in UNREAD else MORE_SKIPPED


class Noted:
    """폴더 `root` 를 걷는 순회 하나가 만난 것을 모은다 - 드물어서 잠금으로. 종류마다 `KEPT_PER_WALK` 까지 이름, 넘으면
    수만."""

    def __init__(self, root: str):
        self.root = root
        self._lock = threading.Lock()
        self._kept: dict = {}
        self._over: Counter = Counter()      # {(MORE · MORE_SKIPPED, `_part`): 수}

    def add(self, row: Row) -> None:
        with self._lock:
            kept = self._kept.setdefault(row.kind, [])
            if len(kept) < KEPT_PER_WALK.get(row.kind, 0):
                kept.append(row)
            else:
                self._over[(_over_kind(row.kind), self._part(row))] += 1

    def _part(self, row: Row) -> str:
        """`root` 바로 아래의 어느 폴더에서 봤나 (이름) - `root` 자신의 목록에서 본 것은 ""."""

        seen_in = os.path.dirname(row.path) if row.kind == SNAPSHOT else row.path
        return seen_in[len(self.root):].strip(os.sep).split(os.sep, 1)[0]

    def rows(self, finished: Optional[Iterable[str]] = None) -> List[Row]:
        """만난 것들 - 넘친 수는 맨 뒤에 `root` 의 줄로.

        걷기가 끊겼으면 `finished` (끝낸 바로 아래 폴더들의 경로) 에서 본 것만. 못 끝낸 폴더는 따로 다시 재고, 거기서 본 것은
        그때 새로 남긴다 - 여기서도 남기면 두 번 센다."""

        ours = None if finished is None else {""} | {os.path.basename(path.rstrip(os.sep)) for path in finished}
        over: Counter = Counter()
        with self._lock:
            rows = [row for kept in self._kept.values() for row in kept if ours is None or self._part(row) in ours]
            for (kind, part), count in self._over.items():
                if ours is None or part in ours:
                    over[kind] += count
        return rows + [Row(kind, self.root, count=count) for kind, count in over.items()]


def from_du(path: str, stderr: Optional[str], finished: Optional[Iterable[str]] = None) -> List[Row]:
    """`du` 로 잰 폴더 `path` - 그 stderr 에 남은 못 읽은 곳들을 순회가 남기는 것과 같은 줄로 (주인 · 권한은 모른다).
    `finished` 는 `Noted.rows` 와 같다."""

    noted = Noted(path)
    files: dict = {}
    for where, reason, kind in partial_read.du_lines(stderr):
        if kind == partial_read.KIND_DIR:
            noted.add(Row(DIR, where, reason))
        else:
            folder, name = os.path.split(where)
            files.setdefault(folder, [0, reason, name])[0] += 1
    for folder, (count, reason, name) in files.items():
        noted.add(Row(FILE, folder, reason, count=count, note=name))
    return noted.rows(finished)


class Budget:
    """계정 하나가 이번 바퀴에 이름으로 남길 수 있는 몫. 이어 잴 때는 이미 남긴 수부터."""

    def __init__(self, unread: int = 0, skipped: int = 0):
        self._lock = threading.Lock()
        self._left = {MORE: KEPT_PER_ACCOUNT - unread, MORE_SKIPPED: SKIPPED_PER_ACCOUNT - skipped}

    def fit(self, path: str, rows: Iterable[Row]) -> List[Row]:
        """폴더 `path` 에서 나온 줄들을 몫에 맞춘다. 넘친 것은 그 폴더의 `MORE` · `MORE_SKIPPED` 한 줄로."""

        kept: List[Row] = []
        over: Counter = Counter()
        with self._lock:
            for row in rows:
                more = _over_kind(row.kind)
                if row.kind == more:
                    over[more] += row.count
                elif self._left[more] > 0:
                    self._left[more] -= 1
                    kept.append(row)
                else:
                    over[more] += 1
        return kept + [Row(kind, path, count=count) for kind, count in over.items()]


# -- 계정 입구 ----------------------------------------------------------------

def survey(path: str, roots: Optional[Iterable[str]] = None,
           is_snapshot: Callable[[str], bool] = snapshots.is_snapshot_dir) -> List[Row]:
    """계정 바로 아래에서 재지 않는 것 - 스냅샷, 링크로 건 폴더, 낱개 파일. `roots` (백업 계정의 담기는 위치) 가 있으면
    낱개 파일 대신 그 위치 밖의 폴더들.

    바퀴를 깔 때 한 번이다. 목록은 방금 읽은 폴더라 다시 읽어도 싸고, 낱개 파일마다 stat 하나가 든다 (`LOOSE_ASKED` 까지 -
    그보다 많으면 크기는 모른다고 둔다)."""

    from .walker import disk_blocks

    rows = [Row(START, "")]
    links: List[str] = []
    files = blocks = 0
    with os.scandir(path) as entries:
        for entry in entries:
            try:
                if entry.is_symlink():
                    links.append(entry.path)
                elif entry.is_dir(follow_symlinks=False):
                    if is_snapshot(entry.name):
                        rows.append(Row(SNAPSHOT, entry.path))
                elif roots is None:
                    files += 1
                    if files <= LOOSE_ASKED:
                        blocks += disk_blocks(entry.stat(follow_symlinks=False))
            except OSError:      # 그사이 지워졌거나 정보를 못 읽는다 - 여기서는 덤이다
                continue
    if files:
        rows.append(Row(LOOSE, path, count=files, size_kb=blocks * 512 // 1024 if files <= LOOSE_ASKED else None))
    beside = [linked_folders(path, sorted(links)[:LINKS_ASKED])]
    if roots is not None:
        beside.append(outside(path, roots, is_snapshot))
    for found in beside:
        rows += found[:KEPT_AT_ENTRANCE]
    over = sum(max(0, len(found) - KEPT_AT_ENTRANCE) for found in beside)
    if over:
        rows.append(Row(MORE_SKIPPED, path, count=over))
    return rows


def linked_folders(path: str, links: Sequence[str]) -> List[Row]:
    """링크 가운데 이 계정 **밖**의 폴더를 가리키는 것. 안을 가리키면 이미 재는 곳이다.

    가리키는 볼륨이 답이 없으면 폴더인지 알 수 없다 - 하나가 답이 없으면 나머지는 더 묻지 않고 모두 남긴다."""

    base = os.path.normpath(path)
    rows, asking = [], True
    for link in links:
        try:
            target = os.readlink(link)
        except OSError:
            continue
        if target.startswith("\\\\?\\"):      # 윈도우(개발 PC)가 붙이는 앞머리
            target = target[4:]
        where = os.path.normpath(os.path.join(path, target))
        if where == base or where.startswith(base + os.sep):
            continue
        if asking:
            try:
                if not answers.within(LINK_SECONDS, lambda at=link: os.path.isdir(at), link):
                    continue
            except answers.NoAnswer:
                logger.info("링크가 가리키는 곳이 답하지 않습니다 - 나머지 링크는 묻지 않습니다: %s", link)
                asking = False
        rows.append(Row(LINK, link, note=target))
    return rows


def outside(path: str, roots: Iterable[str],
            is_snapshot: Callable[[str], bool] = snapshots.is_snapshot_dir) -> List[Row]:
    """백업 계정에서 담기는 위치 밖의 폴더들 - 위치로 내려가는 길목마다 그 옆의 것 (통째로 한 줄)."""

    base = os.path.normpath(path)
    inside = {os.path.normpath(root) for root in roots}
    if base in inside:
        return []
    ways = {base}
    for root in inside:
        above = os.path.dirname(root)
        while above.startswith(base + os.sep):
            ways.add(above)
            above = os.path.dirname(above)
    rows: List[Row] = []
    for way in sorted(ways):
        try:
            with os.scandir(way) as entries:
                beside = sorted(entry.path for entry in entries
                                if entry.is_dir(follow_symlinks=False) and not is_snapshot(entry.name))
        except OSError:
            continue
        rows += [Row(OUTSIDE, child) for child in beside
                 if os.path.normpath(child) not in inside and os.path.normpath(child) not in ways]
    return rows
