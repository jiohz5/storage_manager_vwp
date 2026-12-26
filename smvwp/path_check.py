"""새로고침 때 큰 파일·큰 폴더·run 폴더가 아직 있나 - `lstat` 만 (읽기 전용).

## 왜

스캔 결과는 다음 스캔까지 그대로다. 사람이 큰 파일을 지워도 그 줄은 밤 스캔이 다시 잴
때까지 목록과 합계에 남았다 - 지웠는데 화면은 '아직 거기 있다' 고 말하니 지운 사람이
확인할 길이 없었다. 있나 없나는 stat 한 번이면 안다.

## 무엇을 하나

- 새로고침을 누르면 상세 스캔 탭이 지금 고른 계정의 큰 파일·큰 폴더·run 경로를 넘긴다
  (`ScanTab.recheck_paths`). 여기서 하나씩 `lstat` 한다.
- `FileNotFoundError` 만 '없어짐' 이다. 권한·NFS 오류는 모른다로 둔다 - 없어졌다고 말하면
  사람이 잘못 안다.
- 화면은 없어진 줄을 지우지 않고 '없어짐' 으로 맨 아래에 두고, 합계에서는 뺀다.
- 크기를 다시 재는 것은 아니다 - 폴더 안에서 일부만 지운 것은 다음 스캔이 잰다.
- 그 자리를 확인보다 **나중에** 잰 스캔이 있으면 스캔이 이긴다 (`is_gone(measured_at=)`).

기억은 이 프로세스 안에만 둔다 (창을 다시 열면 다시 새로고침하면 된다). 이 도구는 지우지
않는다 - 여기서도 stat 말고는 아무것도 하지 않는다.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional

from . import raw_names

GONE = "gone"
PRESENT = "present"
UNKNOWN = "unknown"

# 한 번에 보는 경로 수. 고른 계정의 큰 파일(300)·큰 폴더·run(500)이면 넉넉하다 - '모든 계정'
# run 을 켜 둔 채 계정이 아주 많아도 새로고침 한 번이 몇 분씩 NFS 를 두드리지 않게.
RECHECK_LIMIT = 3000
# 이만큼 지나면 남은 경로는 다음 새로고침에 맡긴다 (NFS 가 느릴 때).
RECHECK_BUDGET_SECONDS = 60.0


@dataclass
class Look:
    state: str
    uid: Optional[int] = None
    mtime: Optional[float] = None


@dataclass
class Result:
    checked: int = 0
    gone: List[str] = field(default_factory=list)
    unknown: int = 0
    # 시간이 모자라 못 본 경로 수 (`RECHECK_BUDGET_SECONDS`).
    skipped: int = 0
    seconds: float = 0.0
    looks: Dict[str, Look] = field(default_factory=dict)


_lock = threading.Lock()
# 없다고 본 경로 -> 그때 (epoch 초).
_gone: Dict[str, float] = {}
_version = 0


def look(path: str, stat: Callable = os.lstat) -> Look:
    """한 경로를 한 번 본다."""

    try:
        info = stat(raw_names.real(path))      # DB 에서 온 이름 - 되돌리지 않으면 있는 것도 '없어짐' 이 된다
    except FileNotFoundError:
        return Look(GONE)
    except OSError:
        return Look(UNKNOWN)
    return Look(PRESENT, uid=getattr(info, "st_uid", None), mtime=getattr(info, "st_mtime", None))


def recheck(paths: Iterable[str], stat: Callable = os.lstat, now: Callable = time.time,
            limit: int = RECHECK_LIMIT,
            budget_seconds: float = RECHECK_BUDGET_SECONDS) -> Result:
    """경로들을 다시 보고 기억을 고친다. 작업 스레드에서 부른다 (NFS 면 stat 도 기다린다)."""

    wanted = list(dict.fromkeys(path for path in paths if path))
    result = Result(skipped=max(0, len(wanted) - limit))
    started = time.monotonic()
    gone, present = [], []
    for index, path in enumerate(wanted[:limit]):
        if time.monotonic() - started > budget_seconds:
            result.skipped += len(wanted[:limit]) - index
            break
        seen = look(path, stat)
        result.looks[path] = seen
        result.checked += 1
        if seen.state == GONE:
            gone.append(path)
        elif seen.state == PRESENT:
            present.append(path)
        else:
            result.unknown += 1
    result.gone = gone
    result.seconds = time.monotonic() - started
    record(gone=gone, present=present, when=now())
    return result


def record(gone: Iterable[str] = (), present: Iterable[str] = (), when: Optional[float] = None) -> None:
    """본 것을 기억한다. 답이 바뀐 것이 있으면 `version()` 이 오른다."""

    global _version
    when = time.time() if when is None else when
    changed = False
    with _lock:
        for path in gone:
            if path not in _gone:
                changed = True
            _gone[path] = when
        for path in present:
            if _gone.pop(path, None) is not None:
                changed = True
        if changed:
            _version += 1


def _epoch(stamp) -> Optional[float]:
    try:
        moment = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def gone_at(path: str) -> Optional[float]:
    """없다고 본 때 (epoch 초). 없다고 본 적이 없으면 None."""

    with _lock:
        return _gone.get(path)


def is_gone(path: str, measured_at=None) -> bool:
    """새로고침에서 없다고 봤나. `measured_at`(그 줄을 잰 스캔 시각)이 확인보다 나중이면 아니다."""

    when = gone_at(path)
    if when is None:
        return False
    measured = _epoch(measured_at) if measured_at else None
    return measured is None or measured < when


def version() -> int:
    """기억이 바뀔 때마다 오른다 - 화면이 '다시 그릴까' 를 가르는 데 쓴다."""

    return _version


def forget_all() -> None:
    """시험용 - 기억을 비운다."""

    global _version
    with _lock:
        if _gone:
            _version += 1
        _gone.clear()
