"""한 바퀴에 실제로 얼마나 걸렸고 얼마나 남았나 - 폴더(체크포인트)를 끝낸 때들로 (Qt · DB 없음).

2026-12-24 사용자 "상세 스캔 현황에서 저런 수십 테라바이트의 프로젝트 계정이 1분 · 1시간 완료라는 게 이해가 안 됨".

예전에는 `마지막 서른 폴더의 간격의 중앙값 x 폴더 수` 였다. 폴더의 크기는 아주 고르지 않다 - 시간은 큰 run 몇 개가 다 쓰고
나머지 수백 개는 1초도 안 걸린다. 그래서 가운데 값은 1초 남짓이고, 거기에 폴더 수를 곱하면 여섯 시간 걸린 계정이 몇 분이
된다. 흉내 낸 계정 여덟 개에서 실제보다 6 ~ 156배 짧았다 (2시간 30분 -> '1분', 9시간 27분 -> '1시간 14분'). '하루 한 바퀴
되나' · 완료 일정 · 계정 골라 실행의 걸릴 시간이 다 그 값을 썼다.

중앙값을 쓴 까닭은 밤을 건너는 간격(06시에 멈췄다 22시에 잇는 열여섯 시간)이었다. 그것은 폴더 하나의 예산
(`detail_task_timeout_seconds`, 15분)으로 가른다 - 폴더 하나는 예산을 넘기면 쪼개지므로, 그보다 긴 간격은 재던 때가 아니다
(밤이 바뀜 · 안전장치가 세움). 나머지 간격을 **더하면** 실제로 잰 시간이다.

남은 시간도 폴더 수가 아니라 **지난 바퀴에 그 폴더들에 든 시간**이다. 큰 폴더는 쪼개진 조각이 줄 뒤에 붙어 늘 나중에 재기
때문에, 폴더 수로는 95% 인데 시간은 절반이 남는다."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# 폴더 하나의 예산에 더해 봐주는 틈 (초) - 걷기를 마친 뒤 넣는 시간 (잠김을 기다린 것까지).
SAVE_SLACK = 180.0
# 이보다 오래 비면 따로 나눠 잰 것으로 센다 (`PassTime.stretches`).
STRETCH_GAP = 2 * 3600.0
DEFAULT_BUDGET = 900.0


@dataclass
class PassTime:
    """바퀴 하나를 재는 데 든 시간 (끝낸 바퀴면 한 바퀴, 하는 중이면 지금까지)."""

    seconds: float = 0.0
    folders: int = 0
    stretches: int = 0          # 몇 번에 나눠 쟀나 (밤이 바뀌면 하나 더)
    rough: bool = False         # 간격을 하나도 못 구해 예산으로 위에서 잡은 값
    # 폴더마다 든 시간 (쪼갠 폴더는 쪼개질 때까지) - `left_seconds` 가 쓴다
    own: Dict[str, float] = field(default_factory=dict, repr=False)
    _under: Optional[Dict[str, float]] = field(default=None, repr=False, compare=False)

    @property
    def mean(self) -> float:
        return self.seconds / self.folders if self.folders else 0.0

    @property
    def under(self) -> Dict[str, float]:
        """폴더마다 그 폴더와 그 아래에 든 시간. 끝낸 바퀴는 바뀌지 않으니 한 번만 더한다."""

        if self._under is None:
            under = dict(self.own)
            for path, seconds in self.own.items():
                for head in _above(path):
                    under[head] = under.get(head, 0.0) + seconds
            self._under = under
        return self._under


def _epoch(stamp) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(stamp)).timestamp()
    except (TypeError, ValueError):
        return None


def measure(finishes: Iterable[Tuple[str, object]], budget: float = DEFAULT_BUDGET) -> PassTime:
    """`finishes` 는 끝낸 폴더(끝냄 · 못 잼 · 쪼갬)와 그때 `(경로, ISO 시각)`. `budget` 은 폴더 하나의 예산 (초).

    한 계정은 폴더를 하나씩 재므로 (순회 엔진) 앞 폴더를 끝낸 때부터가 그 폴더의 시간이다. `du` 엔진은 여러 폴더를 함께
    재지만 간격의 합은 그대로 걸린 시간이다. 앞이 없는 첫 폴더와, 재던 때가 아닌 간격 뒤의 폴더는 나머지의 평균으로 -
    하룻밤에 하나씩이라 몇 분 어긋난다."""

    stamps = sorted((at, path.rstrip("/")) for path, at in ((path, _epoch(stamp)) for path, stamp in finishes)
                    if at is not None)
    if not stamps:
        return PassTime()
    limit = max(1.0, float(budget)) + SAVE_SLACK
    steps: List[Optional[float]] = [None]
    stretches = 1
    for (before, _path), (at, _next) in zip(stamps, stamps[1:]):
        gap = at - before
        steps.append(gap if gap <= limit else None)
        stretches += gap > STRETCH_GAP
    known = [step for step in steps if step is not None]
    # 간격이 하나도 없다 (폴더 하나짜리 계정 · 밤마다 하나씩) - 폴더 하나는 예산을 넘지 않는다
    unknown = sum(known) / len(known) if known else float(budget)
    own: Dict[str, float] = {}
    for step, (_at, path) in zip(steps, stamps):
        own[path] = own.get(path, 0.0) + (unknown if step is None else step)
    return PassTime(seconds=sum(own.values()), folders=len(stamps), stretches=stretches, rough=not known, own=own)


def _above(path: str) -> Iterable[str]:
    """`/a/b/c` -> `/a/b`, `/a`."""

    head = path.rpartition("/")[0]
    while head:
        yield head
        head = head.rpartition("/")[0]


def left_seconds(previous: Optional[PassTime], pending: Sequence[str], so_far: PassTime) -> Optional[float]:
    """이번 바퀴에 남은 폴더(`pending`)를 재는 데 걸릴 시간 (초). 근거가 없으면 None, 남은 것이 없으면 0.

    지난 바퀴에 그 폴더와 그 아래에 든 시간의 합이다. 지난번에는 쪼개지 않은 폴더의 조각이면 그 폴더에 든 시간을 한 번만
    (조각이 몇이든), 새로 생긴 폴더는 지난 바퀴의 폴더 평균으로. 지난 바퀴가 없으면(첫 바퀴) 지금까지의 평균 x 개수 -
    거친 값이라 파일 수를 알면 그것으로 낸다 (`first_pass`)."""

    if not pending:
        return 0.0
    if previous is None or not previous.own:
        return so_far.mean * len(pending) if so_far.folders and not so_far.rough else None
    total, pieces = 0.0, set()
    for path in {path.rstrip("/") for path in pending}:
        if path in previous.under:
            total += previous.under[path]
            continue
        head = next((head for head in _above(path) if head in previous.own), None)
        if head is None:
            total += previous.mean
        elif head not in pieces:
            pieces.add(head)
            total += previous.own[head]
    return total


def clock_of(entry) -> Tuple[Optional[float], float, Optional[float]]:
    """상태의 한 줄(`scan_status.AccountScanSnapshot`)에서 `(한 바퀴, 이번 바퀴에 든 시간, 남은 시간)` 초 - 모르면 None.

    판 .24.3 전에 남긴 결과 파일에는 (업데이트 직후, 준비가 끝날 때까지 몇 분) 앞의 둘이 없고 남은 시간은 그 판의
    셈이라 (몇 시간이 몇 분) 쓰지 않는다."""

    whole = getattr(entry, "pass_seconds", None)
    spent = float(getattr(entry, "spent_seconds", 0.0) or 0.0)
    left = getattr(entry, "eta_seconds", None)
    return whole, spent, left if whole or spent else None


def share_done(so_far: PassTime, left: Optional[float]) -> Optional[float]:
    """이번 바퀴를 **시간으로** 얼마나 왔나 (0 ~ 1). 모르면 None."""

    if left is None or so_far.seconds + left <= 0:
        return None
    return so_far.seconds / (so_far.seconds + left)
