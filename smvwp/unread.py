"""못 읽은 곳 - 어디를 어느 단계에서 왜 못 읽었고, 그래서 무엇을 못 얻었나 (Qt 없음).

2026-12-16 사용자: "지금 권한이 어디가 없는지, 없어서 들어가질 못했는지, 어떤 단계로 실패했는지를 알아야
될 것 같고, 그래서 뭘 못 얻은 건지도". 예전 요약은 "재지 못한 경로 N곳" · "덜 세어진 경로 N곳" 한 줄씩이었다.

상태 스냅샷(`scan_status.AccountScanSnapshot`) 이 이미 가진 셋을 단계로 가른다 (DB 를 다시 읽지 않는다):

- 계정 입구 (`STAGE_ACCOUNT`) - 계정 경로 자체를 못 봐 계정을 건너뜀 (`unavailable_*`). 들어가지 못함.
- 맨 위 폴더 (`STAGE_TOP`) - 계정 바로 아래 폴더(체크포인트)를 통째로 못 잼 (`failed_paths`) 이거나, 그 폴더
  자체를 열지 못함 (일부만 읽음의 보기가 그 폴더). 들어가지 못함.
- 안쪽 폴더 (`STAGE_INNER`) - 쪼갠 안쪽 체크포인트를 통째로 못 잼, 또는 걷다가 하위 폴더를 열지 못함
  (`-d` 보기). 위 폴더에는 들어갔다.
- 파일 (`STAGE_FILE`) - 폴더는 열었는데 파일 정보를 못 읽음 (`-f` 보기). 그 파일 하나만 잃는다.
- 시간 초과 (`STAGE_TIMEOUT`) - 들어가서 걷다가 시간 안에 못 끝냄. 다음 실행이 쪼개 다시.
- 모름 (`STAGE_UNKNOWN`) - 이 판 전에 잰 '일부만 읽음' 은 수만 있다.

못 얻은 것 (`lost`) 은 단계마다 정해져 있다 - 크기 · 파일 수 · 큰 파일 · 주인별 · 변화 비교 가운데 무엇을.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from . import partial_read

STAGE_ACCOUNT = "account"
STAGE_TOP = "top"
STAGE_INNER = "inner"
STAGE_FILE = "file"
STAGE_TIMEOUT = "timeout"
STAGE_UNKNOWN = "unknown"
STAGES = (STAGE_ACCOUNT, STAGE_TOP, STAGE_INNER, STAGE_FILE, STAGE_TIMEOUT, STAGE_UNKNOWN)

# 못 얻은 것 - 화면 알약 (`unread.lost.*`)
LOST_ALL = "all"          # 계정 전체 (지난 결과를 그대로 보인다)
LOST_SIZE = "size"        # 그 자리의 크기 (위 폴더 값이 그만큼 작다)
LOST_FILES = "files"      # 파일 수
LOST_LARGE = "large"      # 큰 파일 목록
LOST_OWNERS = "owners"    # 주인(사람)별 사용량
LOST_CHANGE = "change"    # 지난 스캔 대비 (그 자리는 견주기에서 빠진다)
LOST_FILE = "file"        # 그 파일 하나의 크기 · 날짜 · 주인

LOST_BY_STAGE = {
    STAGE_ACCOUNT: (LOST_ALL,),
    STAGE_TOP: (LOST_SIZE, LOST_FILES, LOST_LARGE, LOST_OWNERS, LOST_CHANGE),
    STAGE_INNER: (LOST_SIZE, LOST_FILES, LOST_LARGE, LOST_OWNERS),
    STAGE_FILE: (LOST_FILE,),
    STAGE_TIMEOUT: (LOST_SIZE, LOST_FILES, LOST_LARGE, LOST_OWNERS, LOST_CHANGE),
    STAGE_UNKNOWN: (LOST_SIZE,),
}
# 들어갔나 - 그 자리 안을 하나라도 읽었나 (계정 입구 · 맨 위 폴더를 못 열었으면 아니다)
ENTERED_BY_STAGE = {
    STAGE_ACCOUNT: False, STAGE_TOP: False, STAGE_INNER: False, STAGE_FILE: True,
    STAGE_TIMEOUT: True, STAGE_UNKNOWN: None,
}
# 계정을 건너뛴 까닭 (`nightly_scan.UNAVAILABLE_*`) - 사유 열쇠로
REASON_EMPTY = "empty"
REASON_TIMEOUT = "timeout"
_TIMEOUT_WORDS = ("초 내에 끝나지 않았", "timed out", "timeout")


@dataclass
class Place:
    """못 읽은 자리 하나."""

    account_id: str
    account: str
    stage: str
    path: str               # 그 자리 (모르면 체크포인트 경로)
    reason: str             # `partial_read.REASONS` · REASON_EMPTY · REASON_TIMEOUT
    checkpoint: str = ""    # 그 자리가 든 체크포인트 (맨 위 · 쪼갠 폴더)
    detail: str = ""        # 남은 글 그대로 (첫 줄)
    more: int = 0           # 같은 체크포인트에서 보기에 안 든 것 수

    @property
    def entered(self) -> Optional[bool]:
        return ENTERED_BY_STAGE.get(self.stage)

    @property
    def lost(self) -> tuple:
        return LOST_BY_STAGE.get(self.stage, (LOST_SIZE,))


def _parent(path: str) -> str:
    return path.rstrip("/").rpartition("/")[0]


def _is_top(path: str, root: str) -> bool:
    """계정 바로 아래 폴더인가 - 계정 경로를 모르면 그렇다고 본다."""

    if not root:
        return True
    return _parent(path) == root.rstrip("/")


def _first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0] if (text or "").strip() else ""


def from_account(snapshot, root: str = "") -> List[Place]:
    """계정 하나의 못 읽은 자리들 - 계정 입구 · 통째로 못 잰 폴더 · 일부만 읽은 폴더의 보기."""

    account_id = getattr(snapshot, "account_id", "")
    name = getattr(snapshot, "account_name", "") or account_id
    places: List[Place] = []
    unavailable = getattr(snapshot, "unavailable_reason", None)
    if unavailable:
        detail = getattr(snapshot, "unavailable_detail", "") or ""
        reason = REASON_EMPTY if unavailable == REASON_EMPTY else partial_read.reason_of_text(detail)
        places.append(Place(account_id, name, STAGE_ACCOUNT, root or name, reason, detail=_first_line(detail)))

    for path, message in getattr(snapshot, "failed_paths", None) or ():
        lowered = (message or "").lower()
        if any(word in lowered for word in _TIMEOUT_WORDS):
            stage, reason = STAGE_TIMEOUT, REASON_TIMEOUT
        else:
            stage = STAGE_TOP if _is_top(path, root) else STAGE_INNER
            reason = partial_read.reason_of_text(message)
        places.append(Place(account_id, name, stage, path, reason, checkpoint=path,
                            detail=_first_line(message)))

    for path, message in getattr(snapshot, "partial_details", None) or ():
        part = partial_read.describe(path, message)
        if not part.samples:
            reason = part.reasons[0][0] if part.reasons else partial_read.OTHER
            places.append(Place(account_id, name, STAGE_UNKNOWN, path, reason, checkpoint=path,
                                detail=_first_line(message), more=max(0, (part.count or 1) - 1)))
            continue
        for index, (sample, reason) in enumerate(part.samples):
            kind = part.kind_of(index)
            if sample.rstrip("/") == path.rstrip("/"):
                stage = STAGE_TOP if _is_top(path, root) else STAGE_INNER
            elif kind == partial_read.KIND_DIR:
                stage = STAGE_INNER
            elif kind == partial_read.KIND_FILE:
                stage = STAGE_FILE
            else:
                stage = STAGE_UNKNOWN
            places.append(Place(account_id, name, stage, sample, reason, checkpoint=path,
                                detail=_first_line(message)))
        if part.count and part.count > len(part.samples):
            places[-1].more = part.count - len(part.samples)
    return places


def collect(snapshot, account_paths: Optional[Dict[str, str]] = None) -> List[Place]:
    """모든 계정의 못 읽은 자리 - 단계 차례(계정 입구가 먼저), 같은 단계는 계정 · 경로 순."""

    paths = account_paths or {}
    places: List[Place] = []
    for account in getattr(snapshot, "accounts", None) or ():
        places += from_account(account, paths.get(getattr(account, "account_id", ""), ""))
    order = {stage: index for index, stage in enumerate(STAGES)}
    places.sort(key=lambda place: (order.get(place.stage, len(STAGES)), place.account, place.path))
    return places


def stage_counts(places: Iterable[Place]) -> Dict[str, int]:
    return dict(Counter(place.stage for place in places))


def total_more(places: Iterable[Place]) -> int:
    return sum(place.more for place in places)


def report(places: List[Place], names: Dict[str, str], lost_names: Dict[str, str],
           reason_names: Dict[str, str], head: str, entered_names: Dict[Optional[bool], str]) -> str:
    """복사할 글 - 붙여 넣어 묻기 좋게 한 자리 한 줄 (탭으로 나눔). 이름표는 화면이 준다 (언어)."""

    lines = [head]
    for place in places:
        lost = " · ".join(lost_names.get(key, key) for key in place.lost)
        more = f" (+{place.more})" if place.more else ""
        lines.append("\t".join((
            place.account, names.get(place.stage, place.stage), place.path + more,
            reason_names.get(place.reason, place.reason), entered_names.get(place.entered, "?"), lost,
            place.detail,
        )))
    return "\n".join(lines)
