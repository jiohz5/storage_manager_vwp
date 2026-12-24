"""스캔 결과를 **한눈에 읽히는 몇 줄로** 줄인다 (Qt 없음).

## 왜 필요한가

지금까지 상세 스캔 화면은 표 셋을 세로로 쌓아 놓은 것이었다. 계정별 현황,
증가 경로, 큰 파일. 셋 다 같은 무게라 **결론이 어디에도 없었다.** 아침에
창을 연 사람은 표 셋을 읽고 스스로 요약을 만들어야 했고, 그러면 대부분
안 읽는다.

여기서 만드는 것은 그 요약이다. 표를 없애는 것이 아니라 **그 위에 답을
얹는 것**이다 - 근거는 아래 표에 그대로 있어야 한다.

## 무엇에 답하는가

아침에 사람이 실제로 묻는 것은 넷뿐이다.

1. 어젯밤 스캔이 잘 돌았나.
2. 전부 합쳐 얼마나 늘었나.
3. 어느 계정이 제일 늘었나.
4. 손댈 것이 있나.

## 여기서 지키는 것

**모르는 것은 숫자를 만들지 않는다.** 이전 스캔이 없으면 증가량은 None 이고,
화면은 그것을 '-' 로 보여 준다. 0 으로 채우면 "안 늘었다"가 되는데 그것은
거짓이다.

**증가량은 계정 총량의 차이로 낸다.** 경로별 증감을 더하면 `du` 가 부모와
자식을 함께 주므로 같은 바이트를 여러 번 세게 된다.

## 계정 하나 (2026-12-17)

사용자 "항상 모든 것은 선택한 계정 내에서 보여 줘야지, 계정 상관없이 모두 합친 값은 원하던 바가
아냐". 상세 스캔의 요약 쪽은 `build(account_id=)` 로 화면 머리에서 고른 계정 하나만 줄인다 - 그
계정의 지난 바퀴 · 증감 · 가장 많이 바뀐 폴더(`folders`) · 살펴볼 것. 계정을 안 주면 예전처럼
모든 계정 (홈의 '무엇부터 할까' 와 시험이 쓴다).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from . import large_files as large_files_module
from . import notable, pass_time, unread

# `scan_store.PREVIOUS_UNMEASURED` - 지난 바퀴에 못 잰 곳 (scan_store 를 불러오지 않으려고 값만).
PREVIOUS_UNMEASURED = "unmeasured"


def folder_change(row) -> Optional[int]:
    """증가 경로 한 줄의 증감 (KB). 새 경로는 크기 전체, 지난번에 못 잰 곳은 None (모른다)."""

    row = dict(row)
    if row.get("previous_note") == PREVIOUS_UNMEASURED:
        return None
    previous = row["previous_kb"]
    return row["current_kb"] - (previous if previous is not None else 0)


def account_change(entry) -> Optional[int]:
    """끝난 두 바퀴 사이의 계정 증감 (KB). 견줄 것이 없으면 None.

    스냅숏의 `measured_delta_kb` 다 - 어느 바퀴에서든 못 잰 곳을 양쪽에서 뺀 값
    (`scan_store.comparable_change`). 합계끼리 빼면 지난번에 못 잰 폴더가 통째로
    '늘어난 양' 이 되어 홈의 '무엇부터 할까' 에 없던 급증이 떴다. 그 값이 없는
    것(예전 모양의 가짜 스냅숏)만 두 합계의 차이로 본다."""

    if hasattr(entry, "measured_delta_kb"):
        return entry.measured_delta_kb
    current = getattr(entry, "current_measured_kb", None)
    previous = getattr(entry, "previous_measured_kb", None)
    if current is None or previous is None:
        return None
    return current - previous

# 살펴볼 것 목록에 실을 최대 줄 수.
#
# 다 실으면 목록이 표가 되고, 표가 되면 아까와 같은 문제로 돌아간다. 여기
# 있는 것은 "먼저 볼 것"이지 전부가 아니다.
MAX_FINDINGS = 8

# 계정 증가를 살펴볼 것으로 올릴 문턱은 여기 박아 두지 않는다 (`notable.
# growth_threshold_kb` - 계정 크기의 일정 비율, 바닥값 있음). 예전에는 여기가
# 50GB, 홈의 '무엇부터 할까' 가 200GB 라 같은 증가를 두 화면이 다르게 말했다.

FINDING_LARGE_FILE = "large_file"
FINDING_GROWTH = "growth"
FINDING_FAILED = "failed"
FINDING_PARTIAL = "partial"
# 계정 경로를 못 봐 그 밤을 통째로 건너뛰었다 (`nightly_scan._unavailable_reason`).
FINDING_UNAVAILABLE = "unavailable"
# 크고 거의 통째로 오래 안 바뀐 폴더 (`scan_store.cold_folders`). **지워도 된다는 말이
# 아니다** - 오래됐어도 남겨야 하는 보관본이 있다. 살펴보라는 것이다.
FINDING_COLD = "cold"
# 계정마다 살펴볼 것에 올리는 오래된 폴더 수 - 다 올리면 목록이 그것으로 찬다.
COLD_PER_ACCOUNT = 1


@dataclass
class Finding:
    """살펴볼 것 한 줄. 화면이 문구를 만들 수 있게 재료만 담는다."""

    kind: str
    account: str
    path: str = ""
    size_kb: Optional[int] = None
    delta_kb: Optional[int] = None
    count: int = 0
    # 눈에 띄게 칠할지. 실패처럼 사람이 반드시 봐야 하는 것만 참이다.
    urgent: bool = False
    # 화면이 이 줄에서 그 계정의 세부로 곧장 가려면 이름이 아니라 id 가
    # 있어야 한다 (이름은 바뀌고, 겹칠 수도 있다).
    account_id: str = ""
    # 건너뛴 계정의 까닭(코드)·세부·때. 화면이 자기 언어로 문장을 만든다.
    reason: str = ""
    detail: str = ""
    when: str = ""
    # 큰 파일 줄: 지난 목록과 견줬나 (첫 스캔이면 False - '목록에 없던'을 말할 수 없다),
    # 계정에서 차지하는 비중.
    compared: bool = True
    pct: Optional[float] = None
    # 참고로만 (덜 센 곳이 모두 작은 폴더 안이거나 숨김 - `unread.is_minor`). 목록 맨 뒤.
    minor: bool = False


@dataclass
class AccountGrowth:
    """계정 하나가 지난 스캔 이후 얼마나 늘었나."""

    account_id: str
    name: str
    total_kb: Optional[int] = None
    delta_kb: Optional[int] = None

    @property
    def measured(self) -> bool:
        return self.delta_kb is not None


@dataclass
class FolderChange:
    """고른 계정에서 지난 바퀴 대비 바뀐 폴더 하나 (`entry.growth` 한 줄)."""

    path: str
    current_kb: int
    delta_kb: int


# 요약 오른쪽에 세우는 '가장 많이 바뀐 폴더' 수
FOLDERS_SHOWN = 12


@dataclass
class Digest:
    """아침에 읽을 요약 한 벌."""

    # 1. 잘 돌았나
    scanned_at: Optional[str] = None
    run_status: Optional[str] = None
    run_seconds: Optional[float] = None
    is_running: bool = False

    # 2. 얼마나 늘었나
    total_delta_kb: Optional[int] = None
    accounts_compared: int = 0
    accounts_total: int = 0

    # 3. 어느 계정이
    growth: List[AccountGrowth] = field(default_factory=list)

    # 4. 손댈 것
    findings: List[Finding] = field(default_factory=list)

    # 계정 하나로 좁혔으면 (`build(account_id=)`) - 그 계정, 끝난 바퀴를 처음 잰 때부터 끝낸
    # 때까지(초), 하는 중인 바퀴의 잰 · 모든 폴더 수, 가장 많이 바뀐 폴더 (변화 크기 순).
    account_id: str = ""
    account_name: str = ""
    pass_seconds: Optional[float] = None
    # 그 바퀴를 재는 데 실제로 든 시간 (초, `pass_time`) 과 몇 번에 나눴나 - 밤을 건너면 위의 기간보다 훨씬 짧다.
    need_seconds: Optional[float] = None
    stretches: int = 0
    working_share: Optional[float] = None      # 하는 중인 바퀴를 시간으로 얼마나 왔나 (모르면 None - 폴더 수로)
    working_done: int = 0
    working_total: int = 0
    folders: List[FolderChange] = field(default_factory=list)

    @property
    def biggest(self) -> Optional[AccountGrowth]:
        """가장 많이 늘어난 계정. 잰 것이 없으면 None."""

        grown = [item for item in self.growth if item.delta_kb]
        if not grown:
            return None
        return max(grown, key=lambda item: item.delta_kb)

    @property
    def urgent_count(self) -> int:
        return sum(1 for item in self.findings if item.urgent)


def _run_seconds(run) -> Optional[float]:
    if not run:
        return None
    return _span_seconds(run.get("started_at"), run.get("ended_at"))


def _span_seconds(started, ended) -> Optional[float]:
    if not started or not ended:
        return None
    from datetime import datetime

    try:
        return (
            datetime.fromisoformat(str(ended)) - datetime.fromisoformat(str(started))
        ).total_seconds()
    except (TypeError, ValueError):
        return None


def _as_dict(run):
    """sqlite3.Row 든 dict 든 같은 방식으로 읽게 한다."""

    if run is None:
        return {}
    if isinstance(run, dict):
        return run
    try:
        return {key: run[key] for key in run.keys()}
    except (AttributeError, TypeError):  # pragma: no cover - 방어적 처리
        return {}


def build(snapshot, settings=None, account_id: Optional[str] = None) -> Digest:
    """`nightly_scan.StatusSnapshot` 을 요약으로 줄인다.

    `settings` 는 '많이 늘었다' 의 문턱을 정한다 (`notable`). 안 주면 기본 설정.
    `account_id` 면 그 계정 하나만 (상세 스캔의 요약 쪽)."""

    if settings is None:
        from . import config as config_module

        settings = config_module.Settings()

    run = _as_dict(getattr(snapshot, "latest_run", None))
    digest = Digest(
        run_status=run.get("status"),
        run_seconds=_run_seconds(run),
        is_running=bool(getattr(snapshot, "is_running", False)),
    )

    accounts = list(getattr(snapshot, "accounts", []) or [])
    if account_id is not None:
        accounts = [entry for entry in accounts if entry.account_id == account_id]
        digest.account_id = account_id
        if accounts:
            _fill_account(digest, accounts[0])
    digest.accounts_total = len(accounts)

    total_delta = 0
    compared = 0
    for entry in accounts:
        # 끝난 두 바퀴를 견준다. 스냅숏의 `measured_kb` 는 하는 중인 바퀴의 '지금까지
        # 잰 양'이라, 그것을 쓰면 바퀴가 도는 며칠 동안 계정이 통째로 줄어든 것처럼
        # 적혔다 (그리고 바퀴가 막 끝난 날에는 아예 비교가 없었다).
        current = getattr(entry, "current_measured_kb", None)
        growth = AccountGrowth(
            account_id=entry.account_id,
            name=entry.account_name,
            total_kb=current,
        )
        change = account_change(entry)
        if current is not None and change is not None:
            growth.delta_kb = change
            total_delta += change
            compared += 1
        digest.growth.append(growth)

        if entry.current_scan_at and not digest.scanned_at:
            digest.scanned_at = entry.current_scan_at

    digest.accounts_compared = compared
    # 견준 계정이 하나도 없으면 합계도 없다. 0 으로 두면 "안 늘었다"가 되는데
    # 사실은 "견줄 것이 없다"이다.
    digest.total_delta_kb = total_delta if compared else None
    digest.growth.sort(key=lambda item: -(item.delta_kb or 0))
    digest.findings = _findings(accounts, settings)
    return digest


def _fill_account(digest: Digest, entry) -> None:
    """계정 하나의 지난 바퀴 · 하는 중인 바퀴 · 가장 많이 바뀐 폴더."""

    digest.account_name = entry.account_name
    digest.pass_seconds = _span_seconds(getattr(entry, "current_started_at", None),
                                        getattr(entry, "current_finished_at", None))
    digest.need_seconds, spent, left = pass_time.clock_of(entry)
    digest.stretches = int(getattr(entry, "pass_stretches", 0) or 0)
    if left is not None and spent + left > 0:
        digest.working_share = spent / (spent + left)
    digest.working_done = getattr(entry, "baseline_done", 0) or 0
    digest.working_total = getattr(entry, "baseline_total", 0) or 0
    folders = []
    for row in getattr(entry, "growth", None) or ():
        change = folder_change(row)
        if change:
            folders.append(FolderChange(path=dict(row)["path"], current_kb=dict(row)["current_kb"],
                                        delta_kb=change))
    folders.sort(key=lambda item: -abs(item.delta_kb))
    digest.folders = folders[:FOLDERS_SHOWN]


def _findings(accounts, settings) -> List[Finding]:
    """살펴볼 것을 모은다 - 급한 것부터.

    순서가 곧 사람이 보는 순서다. 실패를 아래에 두면 표 밑으로 밀려 안 보인다.
    """

    urgent: List[Finding] = []
    normal: List[Finding] = []

    for entry in accounts:
        name = entry.account_name

        reason = getattr(entry, "unavailable_reason", None)
        if reason:
            # 계정 경로를 못 봐 그 밤을 통째로 건너뛰었다. 화면의 숫자는 지난
            # 결과 그대로라, 알리지 않으면 "안 늘었네" 로 읽힌다.
            urgent.append(
                Finding(
                    kind=FINDING_UNAVAILABLE, account=name, account_id=entry.account_id,
                    urgent=True, reason=reason,
                    detail=getattr(entry, "unavailable_detail", "") or "",
                    when=getattr(entry, "unavailable_at", None) or "",
                )
            )

        if entry.failed_count:
            urgent.append(
                Finding(
                    kind=FINDING_FAILED, account=name, account_id=entry.account_id,
                    count=entry.failed_count, urgent=True,
                )
            )
        if entry.partial_paths:
            # 권한이 없어 덜 세어진 것이다. 모르고 보면 "안 늘었네"로 잘못
            # 읽으므로 반드시 알려야 한다 - 다만 못 읽은 곳이 모두 작은 폴더 안이거나 숨김(.)이면
            # 참고로 맨 뒤에 (2026-12-21 사용자 "1GB 미만이면 참고 차원으로").
            places = unread.from_account(entry)
            minor = bool(places) and all(place.minor for place in places)
            (normal if minor else urgent).append(
                Finding(
                    kind=FINDING_PARTIAL, account=name, account_id=entry.account_id,
                    count=len(entry.partial_paths), urgent=not minor, minor=minor,
                )
            )

        current = getattr(entry, "current_measured_kb", None)
        for item in large_files_module.build(entry.large_files, current):
            if not item.is_notable:
                continue
            normal.append(
                Finding(
                    kind=FINDING_LARGE_FILE, account=name, path=item.path,
                    account_id=entry.account_id,
                    size_kb=item.size_kb, delta_kb=item.delta_kb,
                    compared=item.compared, pct=item.share_pct,
                )
            )

        delta = account_change(entry)
        if current is not None and delta is not None:
            if delta >= notable.growth_threshold_kb(current, settings):
                normal.append(
                    Finding(
                        kind=FINDING_GROWTH, account=name, account_id=entry.account_id,
                        size_kb=current, delta_kb=delta,
                    )
                )

        for row in (getattr(entry, "cold_folders", None) or [])[:COLD_PER_ACCOUNT]:
            normal.append(
                Finding(
                    kind=FINDING_COLD, account=name, account_id=entry.account_id,
                    path=row["path"], size_kb=row["cold_kb"],
                    count=int(getattr(settings, "detail_scan_cold_days", 180)),
                    when=str(row.get("newest_mtime") or ""),
                )
            )

    # 급한 것 안에서도 순서가 있다. **계정을 통째로 못 본 것**, 경로를 아예 못
    # 잰 것, 덜 세어진 것 순이다 - 앞쪽일수록 숫자가 더 많이 빠져 있다. 계정
    # 순서대로 두면 우연히 이름이 앞선 계정의 경고가 위로 온다.
    order = {FINDING_UNAVAILABLE: 0, FINDING_FAILED: 1}
    urgent.sort(key=lambda item: order.get(item.kind, 2))
    # 나머지는 큰 것부터.
    normal.sort(key=lambda item: (item.minor, -(item.delta_kb or item.size_kb or 0)))
    return (urgent + normal)[:MAX_FINDINGS]
