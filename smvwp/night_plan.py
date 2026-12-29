"""밤 · 주말 · 공휴일에 등록한 계정들이 어느 갈래에서 언제 도나 - 실제 스캔과 같은 줄로 미리 돌려 본다 (Qt 없음).

2026-12-24 사용자 "하루 한 바퀴 되나 부분은 지금 밤 휴일에 걸어 놓은 프로젝트 계정 전부가 어떻게 도느냐가 보여 줘야 함".
예전 어림은 둘이었고 서로도, 실제와도 달랐다 - 완료 일정(`scan_overview`)은 한 볼륨에 몇 개까지인지를 몰랐고, 하루 한
바퀴(`daily_pass`)는 가장 긴 갈래의 시간만 냈다. 이제 둘 다 여기서 낸다: 스캔이 쓰는 줄(`lane_queue.LaneQueue`)에
계정마다의 어림 시간을 먹여, 갈래가 비면 다음 계정이 들어가는 것을 그대로 따라간다.

못 보는 것: 부하 안전장치가 낮춘 시간 · 남의 부하 · 한 볼륨에서 함께 돌 때 서로 느려지는 만큼. 계정마다의 시간은 지난
스캔에서 잰 값이라 (`scan_overview._fill_work`) 그 밤의 형편이 이미 들어 있다.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Collection, Dict, List, Mapping, Optional, Sequence

from . import lane_queue

# 이보다 짧은 일은 이만큼으로 - 그림에서 사라지지 않게, 시작하고 끝내는 품도 있다.
WORK_FLOOR = 60.0


@dataclass
class Work:
    """갈래 하나가 맡을 계정 하나의 남은 일."""

    account_id: str
    name: str
    seconds: float
    backup: bool = False
    resumes: bool = False     # 앞 창에서 이어 온 것


@dataclass
class Turn:
    """한 창에서 계정 하나가 받은 자리."""

    account_id: str
    name: str
    lane: int
    start: datetime
    end: datetime             # 창이 먼저 닫히면 닫히는 때
    left: float = 0.0         # 창이 닫힐 때 남은 일 (초) - 0 이면 이 창에서 끝난다
    backup: bool = False
    resumes: bool = False

    @property
    def finished(self) -> bool:
        return self.left <= 0

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


@dataclass
class Plan:
    """한 창 - 시작하는 차례대로의 자리들과, 창이 닫히도록 갈래를 못 받은 일들."""

    opens: datetime
    closes: Optional[datetime]
    lanes: int
    turns: List[Turn] = field(default_factory=list)
    waiting: List[Work] = field(default_factory=list)

    def turn_of(self, account_id: str) -> Optional[Turn]:
        return next((turn for turn in self.turns if turn.account_id == account_id), None)

    @property
    def finished(self) -> List[Turn]:
        return [turn for turn in self.turns if turn.finished]

    @property
    def carried(self) -> List[Turn]:
        return [turn for turn in self.turns if not turn.finished]

    @property
    def complete(self) -> bool:
        """이 창에서 다 끝나나."""

        return not self.waiting and all(turn.finished for turn in self.turns)

    @property
    def ends_at(self) -> datetime:
        """마지막 자리가 끝나는 때 (없으면 열리는 때)."""

        return max((turn.end for turn in self.turns), default=self.opens)

    @property
    def span(self) -> float:
        """열려서 마지막 자리가 끝날 때까지 (초)."""

        return (self.ends_at - self.opens).total_seconds()

    @property
    def lanes_used(self) -> int:
        return len({turn.lane for turn in self.turns})

    def left_works(self) -> List[Work]:
        """다음 창이 이을 일들 - 하다 만 것부터 (야간 스캔이 도는 차례), 그다음 갈래를 못 받은 것."""

        carried = [Work(turn.account_id, turn.name, turn.left, turn.backup, resumes=True) for turn in self.carried]
        return carried + list(self.waiting)

    def last_lane(self) -> List[Turn]:
        """가장 늦게 끝나는 갈래의 자리들 - 이 갈래를 줄여야 전체가 빨라진다."""

        if not self.turns:
            return []
        lane = max(self.turns, key=lambda turn: turn.end).lane
        return [turn for turn in self.turns if turn.lane == lane]


def fill(opens: datetime, closes: Optional[datetime], works: Sequence[Work], volumes: Mapping[str, str],
         lanes: int, per_volume: int, then: Sequence[Work] = (), urgent: Collection[str] = ()) -> Plan:
    """한 창을 채운다. `works` 는 도는 차례대로, `then` 은 그것이 **모두 끝난 뒤**에 여는 몫 (백업),
    `urgent` 는 먼저 집을 계정들 (`scan_order.urgent`).

    `closes` 가 None 이면 다 끝날 때까지 (한 바퀴에 얼마나 걸리나를 낼 때)."""

    lanes = max(1, int(lanes))
    plan = Plan(opens, closes, lanes)
    left = _fill_share(plan, opens, works, volumes, per_volume, urgent)
    if then:
        if left or plan.carried:
            left = left + list(then)      # 프로젝트가 창이 닫힐 때까지 돈다 - 백업은 열리지 못한다
        else:
            left = _fill_share(plan, plan.ends_at, then, volumes, per_volume, urgent)
    plan.waiting = left
    return plan


def _fill_share(plan: Plan, now: datetime, works: Sequence[Work], volumes: Mapping[str, str],
                per_volume: int, urgent: Collection[str]) -> List[Work]:
    """몫 하나를 갈래에 - 갈래를 못 받은 일들을 돌려준다."""

    queue = lane_queue.LaneQueue(works, volumes, per_volume, urgent)
    idle = list(range(plan.lanes))
    running: List[tuple] = []     # (끝나는 때, 갈래, 차례, 일)
    count = 0
    while True:
        while idle and (plan.closes is None or now < plan.closes):
            work = queue.take()
            if work is None:
                break
            lane = heapq.heappop(idle)
            end = now + timedelta(seconds=max(work.seconds, WORK_FLOOR))
            cut = plan.closes is not None and end > plan.closes
            plan.turns.append(Turn(
                work.account_id, work.name, lane, now, plan.closes if cut else end,
                left=(end - plan.closes).total_seconds() if cut else 0.0,
                backup=work.backup, resumes=work.resumes))
            count += 1
            heapq.heappush(running, (end, lane, count, work))
        if not running:
            break
        end, lane, _count, work = heapq.heappop(running)
        if plan.closes is not None and end >= plan.closes:
            break       # 남은 것은 모두 창이 닫힐 때까지 돈다 - 새로 들어갈 자리가 없다
        now = end
        queue.done(work)
        heapq.heappush(idle, lane)
    return queue.waiting()


def pass_seconds(works: Sequence[Work], volumes: Mapping[str, str], lanes: int, per_volume: int) -> float:
    """이 일들을 다 끝내는 데 걸리는 시간 (창이 닫히지 않는다면)."""

    if not works:
        return 0.0
    return fill(datetime(2000, 1, 1), None, works, volumes, lanes, per_volume).span


def turns_by_lane(plan: Plan) -> Dict[int, List[Turn]]:
    out: Dict[int, List[Turn]] = {}
    for turn in plan.turns:
        out.setdefault(turn.lane, []).append(turn)
    return out
