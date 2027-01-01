"""못 읽은 곳과 뺀 곳 - 어디를 어느 단계에서 왜 못 읽었고, 그래서 무엇을 못 얻었나 (Qt 없음).

2026-12-16 사용자: "지금 권한이 어디가 없는지, 없어서 들어가질 못했는지, 어떤 단계로 실패했는지를 알아야
될 것 같고, 그래서 뭘 못 얻은 건지도". 예전 요약은 "재지 못한 경로 N곳" · "덜 세어진 경로 N곳" 한 줄씩이었다.

목록은 스캔이 이름으로 남긴 줄(`scan_store.left_rows`)과 통째로 못 잰 폴더에서 온다 (`load` - 볼 때 읽는다). 2026-12-29
사용자: "어디를 못 읽었는지도 좀 잘 보여 줘. 다 돌았는데 제외한 dir 이 뭔지 좀". 화면이 5초마다 읽는 상태에는 수만 있다
(`AccountScanSnapshot.left_out`, `tally`). 그 판 전에 잰 바퀴는 폴더마다 보기 다섯 곳뿐이다 (`from_samples`).

못 읽은 곳의 단계:

- 계정 입구 (`STAGE_ACCOUNT`) - 계정 경로 자체를 못 봐 계정을 건너뜀 (`unavailable_*`). 들어가지 못함.
- 맨 위 폴더 (`STAGE_TOP`) - 계정 바로 아래 폴더를 열지 못함. 들어가지 못함.
- 안쪽 폴더 (`STAGE_INNER`) - 걷다가 하위 폴더를 열지 못함. 위 폴더에는 들어갔다.
- 통째로 못 잼 (`STAGE_FAILED`) - 재다가 끝내 못 끝낸 폴더 (`scan_store.failed_paths`): 하위 폴더 없이 파일이 너무 많아
  시간 안에 못 끝냄, 저장소가 답하지 않음, 그 밖의 오류. 그 폴더의 값이 아예 없다.
- 파일 (`STAGE_FILE`) - 폴더는 열었는데 안의 파일 정보를 못 읽음. 그 파일들만 잃는다.
- 더 있음 (`STAGE_UNKNOWN`) - 수만 있다 (상한을 넘었거나, 자리를 안 남기던 때에 잰 것).

못 얻은 것 (`lost`) 은 단계마다 정해져 있다 - 크기 · 파일 수 · 큰 파일 · 주인별 · 변화 비교 가운데 무엇을.

규칙으로 **뺀 곳** (`SKIPPED_STAGES`) 은 못 읽은 것이 아니다 - 스냅샷 폴더, 계정 바로 아래에 링크로 건 폴더, 백업 계정의
담기는 위치 밖, 그리고 폴더에 안 든 낱개 파일 (`left_out`).
"""

from __future__ import annotations

import bisect
import os
import posixpath
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

from . import formatting, i18n, left_out, partial_read, scan_store, sqlite_db

STAGE_ACCOUNT = "account"
STAGE_TOP = "top"
STAGE_INNER = "inner"
STAGE_FILE = "file"
STAGE_FAILED = "failed"
STAGE_UNKNOWN = "unknown"
# 규칙으로 뺀 곳
STAGE_SNAPSHOT = left_out.SNAPSHOT
STAGE_LINK = left_out.LINK
STAGE_OUTSIDE = left_out.OUTSIDE
STAGE_LOOSE = left_out.LOOSE
STAGE_MORE_SKIPPED = left_out.MORE_SKIPPED
SKIPPED_STAGES = (STAGE_LOOSE, STAGE_LINK, STAGE_OUTSIDE, STAGE_SNAPSHOT, STAGE_MORE_SKIPPED)
STAGES = (STAGE_ACCOUNT, STAGE_TOP, STAGE_FAILED, STAGE_INNER, STAGE_FILE, STAGE_UNKNOWN) + SKIPPED_STAGES

# 못 얻은 것 - 화면 알약 (`unread.lost.*`)
LOST_ALL = "all"          # 계정 전체 (지난 결과를 그대로 보인다)
LOST_SIZE = "size"        # 그 자리의 크기 (위 폴더 값이 그만큼 작다)
LOST_FILES = "files"      # 파일 수
LOST_LARGE = "large"      # 큰 파일 목록
LOST_OWNERS = "owners"    # 주인(사람)별 사용량
LOST_CHANGE = "change"    # 지난 스캔 대비 (그 자리는 견주기에서 빠진다)
LOST_FILE = "file"        # 그 파일들의 크기 · 날짜 · 주인

LOST_BY_STAGE = {
    STAGE_ACCOUNT: (LOST_ALL,),
    STAGE_TOP: (LOST_SIZE, LOST_FILES, LOST_LARGE, LOST_OWNERS, LOST_CHANGE),
    STAGE_INNER: (LOST_SIZE, LOST_FILES, LOST_LARGE, LOST_OWNERS),
    STAGE_FILE: (LOST_FILE,),
    STAGE_FAILED: (LOST_SIZE, LOST_FILES, LOST_LARGE, LOST_OWNERS, LOST_CHANGE),
    STAGE_UNKNOWN: (LOST_SIZE,),
    **{stage: (LOST_SIZE, LOST_FILES, LOST_LARGE, LOST_OWNERS) for stage in SKIPPED_STAGES},
}
# 들어갔나 - 그 자리 안을 하나라도 읽었나 (계정 입구 · 맨 위 폴더를 못 열었으면 아니다). 여기 없는 단계는 모른다.
ENTERED_BY_STAGE = {STAGE_ACCOUNT: False, STAGE_TOP: False, STAGE_INNER: False, STAGE_FILE: True}
# `partial_read.REASONS` 말고 더 있는 까닭 - 계정이 비어 보임 (`nightly_scan.UNAVAILABLE_*`), 시간 안에 못 끝냄, 저장소가
# 답하지 않음 (`answers.NoAnswer`). 뒤의 둘은 남은 글로 가른다.
REASON_EMPTY = "empty"
REASON_TIMEOUT = "timeout"
REASON_SILENT = "silent"
OWN_REASONS = (REASON_EMPTY, REASON_TIMEOUT, REASON_SILENT)
_REASON_WORDS = ((REASON_SILENT, "답하지 않"), (REASON_TIMEOUT, "초 내에 끝나지 않"), (REASON_TIMEOUT, "timed out"),
                 (REASON_TIMEOUT, "timeout"))

# 참고로만 띄우는 자리 (2026-12-21 사용자 "못 담은 데 - 1GB 미만이면 그냥 참고 차원으로, 상세 보기 하면
# 이런 게 있었다 정도면. 보니까 home 의 . 으로 시작하는 폴더들이었다"). 못 연 자리 자체의 크기는 알 수
# 없다 (들어가지 못했다) - 그래서 (1) 이름이 . 으로 시작하는 숨김 폴더 · 파일이거나 (2) 그 자리가 든
# 폴더에서 읽은 양이 `MINOR_KB` 미만이면 참고. 계정 입구 · 맨 위 폴더를 통째로 못 연 것은 늘 알린다.
MINOR_KB = 1024 * 1024


@dataclass
class Place:
    """못 읽은 자리 하나."""

    account_id: str
    account: str
    stage: str
    path: str               # 그 자리 (모르면 체크포인트 경로)
    reason: str             # `partial_read.REASONS` · REASON_EMPTY · REASON_TIMEOUT · REASON_SILENT
    checkpoint: str = ""    # 그 자리가 든 체크포인트 (맨 위 · 쪼갠 폴더)
    detail: str = ""        # 남은 글 그대로 (첫 줄)
    more: int = 0           # 이름을 안 남긴 것 수 (이 줄 말고 더)
    folder_kb: Optional[int] = None   # 그 자리가 든 폴더(체크포인트)에서 읽은 양 - 모르면 None
    minor: bool = False     # 참고로만 (`is_minor`)
    files: int = 0          # 파일 수 - 정보를 못 읽은 (STAGE_FILE) · 낱개 (STAGE_LOOSE)
    size_kb: Optional[int] = None     # 낱개 파일의 크기 (STAGE_LOOSE)
    owner: str = ""         # 못 연 폴더의 주인 - 스캔 때 (모르면 "")
    mode: Optional[int] = None        # 그 권한 (`st_mode`)
    note: str = ""          # 링크가 가리키는 곳 (STAGE_LINK) · 못 읽은 파일 이름 하나 (STAGE_FILE)

    @property
    def skipped(self) -> bool:
        """못 읽은 것이 아니라 규칙으로 뺀 곳인가."""

        return self.stage in SKIPPED_STAGES

    @property
    def entered(self) -> Optional[bool]:
        return ENTERED_BY_STAGE.get(self.stage)

    @property
    def lost(self) -> tuple:
        return LOST_BY_STAGE.get(self.stage, (LOST_SIZE,))


def _parts(path: str, root: str) -> List[str]:
    """계정 안에서의 마디들 (계정 경로 자체면 없다) - 계정 밖이면(모르면) 경로 전체."""

    base = root.rstrip("/" + os.sep)
    inside = base and path.startswith(base) and path[len(base):len(base) + 1] in ("", "/", os.sep)
    rest = path[len(base):] if inside else path
    return [part for part in rest.replace(os.sep, "/").split("/") if part]


def _is_top(path: str, root: str) -> bool:
    """계정 바로 아래 폴더인가 - 계정 경로를 모르면 그렇다고 본다."""

    return not root or len(_parts(path, root)) <= 1


def is_hidden(path: str, root: str = "") -> bool:
    """계정 아래 어느 한 마디라도 . 으로 시작하나 (`.cache`, `.local/share` ...) - 계정 경로 자체는 안 본다."""

    return any(part.startswith(".") and part not in (".", "..") for part in _parts(path, root))


def is_minor(place: "Place", root: str = "") -> bool:
    """참고로만 띄울 자리인가 - 숨김이거나 든 폴더가 1GB 미만. 계정 입구와 (숨김이 아닌) 맨 위 폴더는 아니다 - 통째로 못
    열어 크기를 모른다."""

    if place.stage == STAGE_ACCOUNT:
        return False
    if is_hidden(place.path, root):
        return True
    if place.stage in (STAGE_TOP, STAGE_FAILED):
        return False
    return place.folder_kb is not None and place.folder_kb < MINOR_KB


def _reason_of(message: Optional[str]) -> str:
    """통째로 못 본 까닭 - 남은 글에서."""

    lowered = (message or "").lower()
    return next((reason for reason, word in _REASON_WORDS if word in lowered), None) \
        or partial_read.reason_of_text(message)


def _first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0] if (text or "").strip() else ""


def _lost(account_id: str, name: str, root: str, unavailable: Optional[str], detail: Optional[str],
          failed: Optional[Iterable[tuple]]) -> List[Place]:
    """통째로 못 본 것 - 계정 입구와, 재지 못하고 끝난 폴더 `[(경로, 글)]`."""

    places: List[Place] = []
    if unavailable:
        detail = detail or ""
        reason = REASON_EMPTY if unavailable == REASON_EMPTY else _reason_of(detail)
        places.append(Place(account_id, name, STAGE_ACCOUNT, root or name, reason, detail=_first_line(detail)))
    for path, message in failed or ():
        reason = _reason_of(message)
        # 권한이면 그 폴더를 열지 못한 것이다 (`du` 로 잴 때 - 순회는 이런 폴더를 못 잰 것으로 두지 않는다)
        stage = STAGE_FAILED if reason != partial_read.DENIED else STAGE_TOP if _is_top(path, root) else STAGE_INNER
        places.append(Place(account_id, name, stage, path, reason, checkpoint=path, detail=_first_line(message)))
    for place in places:
        place.minor = is_minor(place, root)
    return places


def from_samples(account_id: str, name: str, root: str, details: Iterable[tuple]) -> List[Place]:
    """일부만 읽은 폴더들의 글 `[(경로, 글, 읽은 KB)]` 에 남은 보기 - 폴더마다 다섯까지, 나머지는 수 (`Place.more`)."""

    places: List[Place] = []
    for item in details:
        # `(경로, 글[, 읽은 KB])` - 읽은 양은 2026-12-21 부터 (예전 요약은 두 칸).
        path, message = item[0], item[1]
        folder_kb = item[2] if len(item) > 2 else None
        part = partial_read.describe(path, message)
        if not part.samples:
            reason = part.reasons[0][0] if part.reasons else partial_read.OTHER
            places.append(Place(account_id, name, STAGE_UNKNOWN, path, reason, checkpoint=path,
                                detail=_first_line(message), more=max(0, (part.count or 1) - 1),
                                folder_kb=folder_kb))
            continue
        for index, (sample, reason) in enumerate(part.samples):
            kind = part.kind_of(index)
            itself = sample.rstrip("/") == path.rstrip("/")
            if itself:
                stage = STAGE_TOP if _is_top(path, root) else STAGE_INNER
            elif kind == partial_read.KIND_DIR:
                stage = STAGE_INNER
            elif kind == partial_read.KIND_FILE:
                stage = STAGE_FILE
            else:
                stage = STAGE_UNKNOWN
            # 폴더 자신을 못 열었으면 거기서 읽은 양은 아무 말도 하지 않는다 (늘 0 에 가깝다)
            places.append(Place(account_id, name, stage, sample, reason, checkpoint=path,
                                detail=_first_line(message), folder_kb=None if itself else folder_kb))
        if part.count and part.count > len(part.samples):
            places[-1].more = part.count - len(part.samples)
    for place in places:
        place.minor = is_minor(place, root)
    return places


# 스캔이 남긴 줄의 종류 -> 단계 (못 연 폴더는 자리에 따라 맨 위 · 안쪽)
_STAGE_OF_KIND = {left_out.FILE: STAGE_FILE, left_out.MORE: STAGE_UNKNOWN,
                  **{stage: stage for stage in SKIPPED_STAGES}}


def from_rows(account_id: str, name: str, root: str, rows: Iterable) -> List[Place]:
    """한 바퀴가 이름으로 남긴 줄들 (`scan_store.left_rows.rows`) - 못 읽은 곳과 규칙으로 뺀 곳."""

    places: List[Place] = []
    for row in rows:
        if row.kind == left_out.START:
            continue
        if row.kind == left_out.DIR:
            stage = STAGE_TOP if _is_top(row.path, root) else STAGE_INNER
        else:
            stage = _STAGE_OF_KIND.get(row.kind)
            if stage is None:      # 뒤 판이 남긴 모르는 종류
                continue
        # 수만 남은 줄은 그 자체가 하나다 (`number`)
        more = max(0, row.count - 1) if row.kind in (left_out.MORE, left_out.MORE_SKIPPED) else 0
        place = Place(account_id, name, stage, row.path, row.reason, more=more, folder_kb=row.folder_kb,
                      files=row.count if row.kind in (left_out.FILE, left_out.LOOSE) else 0, size_kb=row.size_kb,
                      owner=row.owner, mode=row.mode, note=row.note)
        place.minor = not place.skipped and is_minor(place, root)
        places.append(place)
    return places


@dataclass
class Listing:
    """계정 하나의 목록 (`load`)."""

    places: List[Place] = field(default_factory=list)
    whole: bool = True              # 이름이 다 남은 바퀴인가 - 아니면 폴더마다 다섯 곳까지뿐인 옛 판의 것이 섞였다
    entrance: bool = True           # 계정 바로 아래(스냅샷 · 링크 · 낱개 파일)를 살폈나
    finished: bool = True           # 끝낸 바퀴의 것인가 - 아니면 첫 바퀴를 재는 중이라 지금까지 만난 것뿐
    scanned_at: Optional[str] = None      # 그 바퀴를 끝낸 때 (UTC ISO)

    def counts(self) -> dict:
        return counts(self.places, self.whole, self.entrance)


def counts(places: Iterable[Place], whole: bool = True, entrance: bool = True) -> dict:
    """상태에 싣는 수 (`AccountScanSnapshot.left_out`) - 알릴 못 읽은 곳 · 참고 · 뺀 곳 · 폴더에 안 든 낱개 파일의 KB."""

    found = {"unread": 0, "minor": 0, "skipped": 0, "loose_files": 0, "loose_kb": 0, "whole": whole, "entrance": entrance}
    for place in places:
        found["skipped" if place.skipped else "minor" if place.minor else "unread"] += 1 + place.more
        if place.stage == STAGE_LOOSE:
            found["loose_files"] += place.files
            found["loose_kb"] += place.size_kb or 0
    return found


@dataclass
class Tally:
    """계정 하나의 수 - 메뉴의 알약 · 요약 카드가 쓴다 (목록을 읽지 않고)."""

    unread: int = 0
    minor: int = 0
    skipped: int = 0
    loose_files: int = 0
    loose_kb: int = 0
    whole: bool = True
    entrance: bool = True


def tally(entry, root: str = "") -> Tally:
    """상태의 한 계정(`AccountScanSnapshot`)에서 - 계정 입구 · 통째로 못 잰 폴더는 상태에, 나머지는 센 수에 (`counts`)."""

    lost = _lost("", "", root, getattr(entry, "unavailable_reason", None), getattr(entry, "unavailable_detail", ""),
                 getattr(entry, "failed_paths", None))
    listed = sum(place.stage != STAGE_ACCOUNT for place in lost)
    unlisted = max(0, (getattr(entry, "failed_count", 0) or 0) - listed)
    known = met_counts(entry, root)
    minor = sum(place.minor for place in lost)
    return Tally(unread=known.get("unread", 0) + len(lost) - minor + unlisted, minor=known.get("minor", 0) + minor,
                 skipped=known.get("skipped", 0), loose_files=known.get("loose_files", 0),
                 loose_kb=known.get("loose_kb", 0), whole=bool(known.get("whole")), entrance=bool(known.get("entrance")))


def met_counts(entry, root: str = "") -> dict:
    """상태의 한 계정에서 재다 만난 것의 수 (`counts`) - 통째로 못 잰 폴더는 빼고. 이 칸이 없는 상태(옛 판이 쓴 결과
    파일)는 글에 남은 보기로 센다."""

    known = getattr(entry, "left_out", None)
    if known:
        return known
    return counts(from_samples("", "", root, _details(entry)), whole=False, entrance=False)


def _details(entry) -> Sequence[tuple]:
    return getattr(entry, "partial_details", None) or [
        (path, None) for path in getattr(entry, "partial_paths", None) or ()]


def main_reason(entry, root: str = "") -> str:
    """상태의 한 계정에서 가장 많은 까닭 하나 - 알릴 곳이 있으면 그것들에서, 작은 자리뿐이면 거기서. 모르면 ""."""

    places = _lost("", "", root, getattr(entry, "unavailable_reason", None), getattr(entry, "unavailable_detail", ""),
                   getattr(entry, "failed_paths", None)) + from_samples("", "", root, _details(entry))
    counted: Counter = Counter()
    for place in [place for place in places if not place.minor] or places:
        counted[place.reason] += 1 + place.more
    reason = counted.most_common(1)[0][0] if counted else ""
    return "" if reason == partial_read.OTHER else reason


def met(conn, account_id: str, name: str, root: str, generation: int,
        details: Optional[Sequence[tuple]] = None) -> Listing:
    """한 바퀴가 만난 것 - 이름으로 남긴 줄들과, 그 판 전에 잰 폴더는 글에 남은 보기로. 통째로 못 잰 폴더는 빼고
    (`load` 가 더한다). `details` 는 이미 읽었으면 준다 (`scan_store.partial_details`)."""

    rows = scan_store.left_rows.rows(conn, account_id, generation)
    start = next((row for row in rows if row.kind == left_out.START), None)
    places = from_rows(account_id, name, root, rows)
    if start is None:
        if details is None:
            details = scan_store.partial_details(conn, account_id, generation)
        named = sorted(place.path for place in places if not place.skipped)
        places += from_samples(account_id, name, root, [item for item in details if not _covers(named, item[0])])
    return Listing(places, whole=start is not None, entrance=start is not None and start.reason != left_out.UNSEEN)


def _covers(named: List[str], folder: str) -> bool:
    """`named` (정렬된 경로) 가운데 `folder` 자신이나 그 아래 것이 있나 - 있으면 그 폴더는 이름을 남기는 판이 쟀다."""

    for start in (folder, folder.rstrip("/" + os.sep) + "/", folder.rstrip("/" + os.sep) + os.sep):
        at = bisect.bisect_left(named, start)
        if at < len(named) and (named[at] == folder if start == folder else named[at].startswith(start)):
            return True
    return False


# 목록에 이름으로 싣는 통째로 못 잰 폴더 수
FAILED_LISTED = 2000


def load(data_dir, account) -> Listing:
    """계정 하나의 목록을 스캔 DB 에서 - 마지막으로 끝낸 바퀴의 것 (화면의 크기가 그 바퀴의 것이다). 아직 한 바퀴도 못
    끝냈으면 재는 중인 바퀴에서 지금까지 만난 것. 창은 이 화면을 볼 때 작업 스레드에서 부른다."""

    with scan_store.session(data_dir) as conn, sqlite_db.read_snapshot(conn):
        return read(conn, account)


def read(conn, account) -> Listing:
    account_id, name, root = account.account_id, account.name, account.path
    state = (scan_store.account_states(conn).get(account_id) or scan_store.AccountScanState(account_id=account_id))
    finished = state.last_completed_generation
    listing = met(conn, account_id, name, root, finished or state.working_generation)
    failed = scan_store.failed_paths(conn, account_id, finished, state.working_generation, limit=FAILED_LISTED)
    lost = _lost(account_id, name, root, state.unavailable_reason, state.unavailable_detail, failed)
    gone = {place.path for place in lost}
    listing.places = arranged(lost + [place for place in listing.places if place.skipped or place.path not in gone])
    listing.finished = bool(finished)
    listing.scanned_at = state.last_completed_at if finished else None
    return listing


_ORDER = {stage: index for index, stage in enumerate(STAGES)}


def arranged(places: Iterable[Place]) -> List[Place]:
    """못 읽은 곳, 뺀 곳, 그리고 참고는 맨 아래. 그 안에서는 단계(계정 입구가 먼저) · 계정 · 경로 순."""

    return sorted(places, key=lambda place: (place.minor, place.skipped, _ORDER.get(place.stage, len(STAGES)),
                                             place.account, place.path))


# -- 묶어 보기 ----------------------------------------------------------------
# 세 묶음 - 화면의 거르기 단추
UNREAD, SKIPPED, MINOR = "unread", "skipped", "minor"
GROUPS = (UNREAD, SKIPPED, MINOR)


def group_of(place: Place) -> str:
    return SKIPPED if place.skipped else MINOR if place.minor else UNREAD


def number(places: Iterable[Place]) -> int:
    """자리 수 - 이름을 안 남긴 것까지."""

    return sum(1 + place.more for place in places)


def by_folder(places: Sequence[Place], root: str = "") -> List[Tuple[str, int]]:
    """어디에 많나 - 자리들이 갈라지는 첫 폴더마다 `(계정 안 경로, 자리 수)`, 많은 것부터. 계정 바로 아래에 바로 있는 것(낱개
    파일)은 뺀다."""

    inside = [(_parts(place.path, root), 1 + place.more) for place in places]
    inside = [(parts, count) for parts, count in inside if parts]
    if not inside:
        return []
    shared = min(len(os.path.commonprefix([parts for parts, _count in inside])),
                 min(len(parts) for parts, _count in inside) - 1)
    counts: Counter = Counter()
    for parts, count in inside:
        counts["/".join(parts[:shared + 1])] += count
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def is_under(place: Place, folder: str, root: str = "") -> bool:
    """`by_folder` 의 그 폴더 것인가."""

    wanted = folder.split("/")
    return _parts(place.path, root)[:len(wanted)] == wanted


# -- 글 -----------------------------------------------------------------------
def stage_name(stage: str) -> str:
    return i18n.t(f"unread.stage.{stage}")


def reason_name(reason: str) -> str:
    """까닭의 이름 - 이 판이 모르는 것(더 새 판이 남겼거나 옛 기록)은 '기타'. 열쇠가 그대로 보이지 않게."""

    if reason in OWN_REASONS:
        return i18n.t(f"unread.reason.{reason}")
    return partial_read.reason_name(reason if reason in partial_read.REASONS else partial_read.OTHER)


def about(place: Place) -> str:
    """그 자리의 까닭 한 마디 - 못 읽은 곳은 사유와 수, 뺀 곳은 가리키는 곳 · 크기 (표의 칸 · 보고서)."""

    if place.stage == STAGE_LINK:
        return f"→ {place.note}"
    if place.stage == STAGE_LOOSE:
        size = i18n.t("unread.about.no_size") if place.size_kb is None else formatting.format_kb(place.size_kb)
        return i18n.t("unread.about.loose", count=f"{place.files:,}", size=size)
    if place.stage in (STAGE_SNAPSHOT, STAGE_OUTSIDE):
        return i18n.t(f"unread.about.{place.stage}")
    if not place.reason:      # 이름 없이 수만 남은 줄
        return i18n.t("unread.about.count", count=f"{place.more + 1:,}")
    words = [reason_name(place.reason)]
    if place.files > 1:
        words.append(i18n.t("unread.about.files", count=f"{place.files:,}"))
    if place.more:
        words.append(i18n.t("unread.about.more", count=f"{place.more:,}"))
    if place.reason == partial_read.OTHER and place.stage in (STAGE_ACCOUNT, STAGE_FAILED) and place.detail:
        words.append(place.detail)      # '기타' 만으로는 아무 말도 안 된다 - 남은 글을 그대로
    return " · ".join(words)


def measured_by(place: Place, accounts: Iterable) -> str:
    """링크가 가리키는 곳을 재는 계정의 이름 - 등록한 어느 계정 아래도 아니면 ""."""

    if place.stage != STAGE_LINK or not place.note:
        return ""
    target = posixpath.normpath(posixpath.join(posixpath.dirname(place.path), place.note))
    inside = [account for account in accounts if (target + "/").startswith(account.path.rstrip("/") + "/")]
    return max(inside, key=lambda account: len(account.path)).name if inside else ""
