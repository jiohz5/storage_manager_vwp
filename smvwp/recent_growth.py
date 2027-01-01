"""최근 늘어난 곳 - 하루 · 일주일 · 한 달 사이 크기를 바꾼 폴더 · 큰 파일 (2026-12-16, Qt 없음).

사용자 "며칠 새에 늘어난 용량을 추적하고 싶은데, 최근 용량 증가 요인을 1일 · 1주 · 1달 정도로
추려서 큰 파일이건 큰 폴더건 변화를 준 항목을 따로 보게".

- 바퀴마다 남긴 바뀐 곳 (`scan_store.changes`) 에서 기간 안에 끝낸 바퀴의 줄을 모은다. 한 곳이
  여러 바퀴에 걸쳐 바뀌었으면 첫 바퀴의 '전' 과 마지막 바퀴의 '지금' 을 잇는다.
- **누가 늘렸나로 접는다** - 폴더가 늘면 그 위 폴더도 모두 같은 만큼 는다. 안쪽의 한 곳(폴더 ·
  파일)이 그 폴더 변화의 `CULPRIT`(80%) 넘게를 설명하면 바깥 폴더는 접고 안쪽을 남긴다
  (`Item.explains` 에 접은 가장 바깥 폴더).
- 계정 합계는 폴더 이력(바퀴를 끝낼 때의 계정 바로 아래 폴더 합)으로 - 기간 안 마지막 바퀴와
  기간 앞 마지막 바퀴.
- 기간은 바퀴를 **끝낸 때** 로 가른다. '하루' 는 24시간 + `SLACK`(6시간) - 어제 새벽에 끝난 바퀴가
  아침에 빠지지 않게. 바퀴가 며칠에 한 번 끝나는 계정은 앞 바퀴가 기간보다 앞일 수 있다 - 줄마다
  견준 구간(`since` -> `at`)을 함께 낸다.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Collection, Dict, List, Optional

from .scan_store import changes as changes_module

PERIOD_DAY = "day"
PERIOD_WEEK = "week"
PERIOD_MONTH = "month"
PERIODS = (PERIOD_DAY, PERIOD_WEEK, PERIOD_MONTH)
PERIOD_DAYS = {PERIOD_DAY: 1, PERIOD_WEEK: 7, PERIOD_MONTH: 30}
SLACK = timedelta(hours=6)
CULPRIT = 0.8
# 계정 합계의 '기간 앞 마지막 바퀴' 를 찾으려고 더 앞까지 읽는다 (큰 계정은 바퀴가 길다).
TOTALS_DAYS = 120

FOLDABLE = (changes_module.KIND_FOLDER, changes_module.KIND_DIR)


@dataclass
class History:
    """창의 상태 작업자가 읽어 두는 것 - 기간을 바꿔도 다시 읽지 않는다."""

    changes: List[changes_module.Change] = field(default_factory=list)
    totals: Dict[str, List[tuple]] = field(default_factory=dict)
    first_at: Optional[str] = None
    loaded_at: Optional[datetime] = None


def load(data_dir: Path, now: Optional[datetime] = None) -> History:
    from . import scan_store

    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=PERIOD_DAYS[PERIOD_MONTH]) - SLACK).isoformat()
    totals_since = (now - timedelta(days=TOTALS_DAYS)).isoformat()
    with scan_store.session(Path(data_dir)) as conn:
        return History(
            changes=changes_module.read(conn, since),
            totals=changes_module.pass_totals(conn, totals_since),
            first_at=changes_module.first_at(conn),
            loaded_at=now,
        )


@dataclass
class AccountGrowth:
    account_id: str
    before_kb: Optional[int]     # 기간 앞 마지막 바퀴 - 없으면 None
    after_kb: int                # 기간 안 마지막 바퀴
    since: Optional[str]
    at: str
    passes: int                  # 기간 안에 끝낸 바퀴 수

    @property
    def delta_kb(self) -> Optional[int]:
        return None if self.before_kb is None else self.after_kb - self.before_kb


@dataclass
class Item:
    account_id: str
    kind: str
    path: str
    before_kb: Optional[int]     # None - 지난 상위 목록에 없었다 (모른다)
    after_kb: int
    since: Optional[str]
    at: str
    passes: int
    note: Optional[str] = None
    explains: Optional[str] = None   # 이 줄이 그 변화의 대부분인 가장 바깥 폴더 (접힌 것)
    share: Optional[float] = None    # 그 폴더 변화 중 이 줄의 몫

    @property
    def delta_kb(self) -> int:
        return self.after_kb - (self.before_kb or 0)


@dataclass
class Recent:
    period: str
    start: datetime
    now: datetime
    accounts: List[AccountGrowth] = field(default_factory=list)
    items: List[Item] = field(default_factory=list)
    folded: int = 0
    first_at: Optional[str] = None
    quiet: List[str] = field(default_factory=list)  # 기간 안에 끝낸 바퀴가 없는 계정
    # 기간 안에서 맨 위 폴더만 아는 바퀴의 마지막 끝 (지난 기록으로 채운 것, `changes.NOTE_TOP`) - 그때까지는
    # 안쪽 폴더 · 파일 줄이 없다.
    shallow_until: Optional[str] = None

    @property
    def collecting_since(self) -> Optional[str]:
        """바뀐 곳을 모으기 시작한 때가 기간 안이면 그때 - 그 앞의 변화는 줄에 없다."""

        if self.first_at is not None and self.first_at > self.start.isoformat():
            return self.first_at
        return None

    @property
    def never_collected(self) -> bool:
        """아직 한 줄도 없다 - 이 판으로 바퀴를 하나도 끝내지 않았다."""

        return self.first_at is None


def period_start(period: str, now: datetime) -> datetime:
    return now - timedelta(days=PERIOD_DAYS[period]) - SLACK


def _join(events: List[changes_module.Change]) -> Optional[Item]:
    first, last = events[0], events[-1]
    note = None
    if first.note in (changes_module.NOTE_NEW, changes_module.NOTE_UNLISTED):
        note = first.note
    if last.note == changes_module.NOTE_GONE:
        note = None if first.note == changes_module.NOTE_NEW else changes_module.NOTE_GONE
    item = Item(
        account_id=first.account_id, kind=first.kind, path=first.path,
        before_kb=first.before_kb, after_kb=last.after_kb or 0,
        since=first.since, at=last.at, passes=len(events), note=note,
    )
    if item.delta_kb == 0:
        return None
    return item


def fold(items: List[Item]) -> "tuple[List[Item], int]":
    """안쪽 한 곳이 바깥 폴더 변화의 `CULPRIT` 넘게를 설명하면 바깥을 접는다. `(남은 줄, 접은 수)`."""

    by_account: Dict[str, List[Item]] = {}
    for item in items:
        by_account.setdefault(item.account_id, []).append(item)
    kept: List[Item] = []
    folded = 0
    for rows in by_account.values():
        rows.sort(key=lambda item: item.path)
        paths = [item.path for item in rows]
        hidden = set()
        for index, outer in enumerate(rows):
            if outer.kind not in FOLDABLE or not outer.delta_kb:
                continue
            low = bisect.bisect_left(paths, outer.path + "/")
            high = bisect.bisect_left(paths, outer.path + "0")
            best = None
            for inner in rows[low:high]:
                same_sign = (inner.delta_kb > 0) == (outer.delta_kb > 0)
                if same_sign and abs(inner.delta_kb) >= CULPRIT * abs(outer.delta_kb):
                    if best is None or abs(inner.delta_kb) > abs(best.delta_kb) or (
                            abs(inner.delta_kb) == abs(best.delta_kb) and len(inner.path) > len(best.path)):
                        best = inner
            if best is not None:
                hidden.add(index)
                # 가장 바깥 폴더를 적는다 - 경로 순이라 바깥이 먼저 온다.
                if best.explains is None:
                    best.explains = outer.path
                    best.share = best.delta_kb / outer.delta_kb
        folded += len(hidden)
        kept.extend(item for index, item in enumerate(rows) if index not in hidden)
    return kept, folded


def outermost(items: List[Item]) -> List[Item]:
    """합을 낼 때 셀 줄 (큰 변화부터) - 바깥 폴더도 줄로 서 있으면 안쪽 것은 뺀다. 바깥 폴더의 변화에 이미 들어 있다.

    폴더 하나(+20 GB)와 그 안의 둘(+10 GB 씩)을 다 더해 '늘어난 합 +40 GB' 라고 했다 (2027-01-02)."""

    counted, kept = set(), []
    for item in sorted(items, key=lambda item: (item.path.count("/"), -abs(item.delta_kb))):
        at = item.path
        while at and (item.account_id, at) not in counted:
            at = at.rpartition("/")[0]
        if not at:
            counted.add((item.account_id, item.path))
            kept.append(item)
    return sorted(kept, key=lambda item: -abs(item.delta_kb))


def _accounts(totals: Dict[str, List[tuple]], start_iso: str) -> "tuple[List[AccountGrowth], List[str]]":
    grown, quiet = [], []
    for account_id, points in totals.items():
        inside = [point for point in points if point[0] >= start_iso]
        if not inside:
            quiet.append(account_id)
            continue
        before = [point for point in points if point[0] < inside[0][0]]
        base = before[-1] if before else None
        grown.append(AccountGrowth(
            account_id=account_id, before_kb=base[1] if base else None, after_kb=inside[-1][1],
            since=base[0] if base else None, at=inside[-1][0], passes=len(inside),
        ))
    grown.sort(key=lambda entry: -(entry.delta_kb or 0))
    return grown, quiet


def view(history: Optional[History], period: str, now: Optional[datetime] = None,
         accounts: Optional[Collection[str]] = None) -> Recent:
    """그 기간의 계정 합계와 바뀐 곳 (늘어난 것부터, 줄어든 것은 끝에). `accounts` 를 주면 그 계정들의 것만 - 접은
    수와 '언제까지는 맨 위만' 도 그 안에서 센다."""

    now = now or datetime.now(timezone.utc)
    start = period_start(period, now)
    recent = Recent(period=period, start=start, now=now)
    if history is None:
        return recent
    start_iso = start.isoformat()
    groups: Dict[tuple, List[changes_module.Change]] = {}
    for change in sorted(history.changes, key=lambda change: change.at):
        if change.at >= start_iso and (accounts is None or change.account_id in accounts):
            groups.setdefault((change.account_id, change.kind, change.path), []).append(change)
            if change.note == changes_module.NOTE_TOP:
                recent.shallow_until = max(recent.shallow_until or change.at, change.at)
    items = [item for item in (_join(events) for events in groups.values()) if item is not None]
    items, recent.folded = fold(items)
    items.sort(key=lambda item: (-item.delta_kb, item.account_id, item.path))
    recent.items = items
    recent.accounts, recent.quiet = _accounts(
        {account_id: points for account_id, points in history.totals.items()
         if accounts is None or account_id in accounts}, start_iso)
    recent.first_at = history.first_at
    return recent
