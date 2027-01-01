"""상세 스캔이 어디까지 왔고 언제 끝나나 - 홈과 스캔 탭 '현황' 이 쓰는 숫자 (Qt 없음).

실기에서 나온 말: "날마다 스캔을 하는데 뭘 했는지 어디까지 했는지를 모르겠다,
어디까지 스캔되고 스토리지가 어떤 상황인지 판단이 힘들다." 화면에는 계정마다
진행 숫자만 있었고 전체 그림과 끝나는 날이 없었다.

## '모든 계정 한 바퀴'

상세 스캔은 계정마다 따로 돌고, 하룻밤에 다 못 돌면 다음 밤에 이어 간다. 그래서
"모든 계정을 한 번씩 다시 재는 일" 을 한 바퀴로 센다. 바퀴가 시작된 뒤에 끝낸
계정은 '끝남', 지금 재다 만 계정은 '하는 중', 아직이면 '대기', 지난번에 경로를
못 본 계정은 '못 봄' 이다. '못 봄' 은 바퀴가 끝나는 것을 막지 않는다 - 경로가
돌아오기 전에는 잴 수 없다.

바퀴의 시작은 야간 스캔이 스캔 DB 에 남긴다 (`nightly_scan.advance_pass`): 볼 수
있는 계정이 모두 끝나면 그때가 다음 바퀴의 시작이다. 아직 남긴 적이 없으면(이
판으로 업데이트한 직후) 가장 오래전에 끝낸 계정의 완료 시각으로 어림한다 - 그
계정은 '대기', 그 뒤에 끝낸 계정은 '끝남' 이 된다.

**다 돈 바퀴는 다음 시간창이 열릴 때까지 끝난 것이다** (`_last_whole` · `opening_after`). 예전에는 마지막 계정이 끝나는 순간 다음 바퀴로 넘어가,
밤마다 아홉 계정을 다 끝내는 실기의 화면이 아침부터 밤까지 `0% · 대기 9` 였다 (2026-12-31 사용자 "이 바퀴가 0% + 이 밤
+1% 로 나옴"). 그동안의 일정은 다음 바퀴의 것이다 (`Overview.next_start`). 휴일 구간은 계정마다 한 바퀴만이라
(2026-12-26 결정) 그 구간이 끝나고 다음 밤이 열릴 때까지다 - 토요일에 '오늘 밤 9개' 라 하면 거짓이다 (`_schedule`).

## 완료 예상

남은 계정을 야간 스캔이 도는 순서(`nightly_scan._fair_order` 와 같은 규칙: 하다 만
것, 한 번도 못 끝낸 것, 오래전에 끝낸 것)대로 밤 시간창에 채운다 - 빈 갈래가 다음 계정을
집는 것까지 실제 스캔과 같은 줄로 (`night_plan`). 계정 하나의 일은 **지난 바퀴를 재는 데
실제로 든 시간**이고, 하다 만 계정은 지난 바퀴에 그 남은 폴더들에 든 시간이다 (`pass_time`).
한 번도 못 끝낸 계정은 다른 계정들의 가운데 값을 빌린다. 진행률도 시간으로 낸다 - 폴더 수로는
큰 폴더가 뒤에 남아 95% 인데 시간은 절반이 남는다.

(2026-12-24 까지는 폴더 하나에 걸린 시간의 중앙값 x 폴더 수였다 - 여섯 시간짜리 계정이 몇 분으로 나왔다.)

백업 계정은 어느 밤이든 걸 프로젝트가 없는 빈 갈래에서 돈다 (`lane_queue`, 2026-12-30 부터 - 그 전에는 프로젝트가 모두
끝난 뒤에야).
평일 낮에도 돌아 이 어림보다 이르게 끝날 수 있다 - 여기서는 밤만 센다.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from typing import Dict, List, Optional

from . import (
    first_pass, formatting, i18n, night_plan, notable, pass_time, paths, scan_digest, scan_order, scan_window, tiers, unread,
)

DONE = "done"          # 이번 바퀴에 끝냈다
DOING = "doing"        # 재다 말았다 (다음 밤에 이어서)
WAITING = "waiting"    # 이번 바퀴에 아직
UNSEEN = "unseen"      # 지난번에 경로를 못 봤다

# 근거가 하나도 없을 때의 어림 - 한 바퀴 80분, 폴더 40개.
FALLBACK_SECONDS = 80 * 60.0
# 바퀴를 처음 잰 때부터 마지막까지가 이보다 짧으면 한 번에 잰 것으로 본다 (`_spanned_seconds`).
ONE_SITTING = 16 * 3600.0
FALLBACK_DIRS = 40

# 일정은 이 밤 수까지만 채운다. 그보다 길면 "몇 밤 넘게" 로만 말한다.
MAX_NIGHTS = 14
# 파일을 더한 값과 df 가 이만큼 넘게 다르면 따로 말한다 (`AccountCoverage.gap_kb`).
GAP_SHARE = 0.05
GAP_MIN_KB = 10 * 1024 * 1024
GAP_NAMES = 4          # 아래에 따로 걸린 볼륨의 이름은 이만큼만


@dataclass
class AccountCoverage:
    account_id: str
    name: str
    state: str
    done_dirs: int = 0                 # 이번 바퀴에 잰 디렉터리
    total_dirs: int = 0                # 이번 바퀴에 잴 디렉터리 (대기면 지난번 수로 어림)
    estimated_total: bool = False      # total_dirs 가 어림인가
    last_completed_at: Optional[datetime] = None   # 마지막으로 한 바퀴를 끝낸 때 (현지)
    period_start: Optional[datetime] = None        # 보여 주는 결과를 처음 잰 때
    period_end: Optional[datetime] = None          # ... 마지막으로 잰 때
    working_started_at: Optional[datetime] = None  # 하는 중이면 그 세대를 처음 잰 때
    measured_kb: Optional[int] = None  # 끝난 세대를 다 더한 양
    # 지난 스캔 대비 증감 - 두 바퀴 모두 잰 곳끼리 (`scan_digest.account_change`).
    # 견줄 바퀴가 없으면 None. `change_excluded` 는 한쪽에서 못 재 양쪽에서 뺀 자리 수.
    change_kb: Optional[int] = None
    previous_kb: Optional[int] = None
    change_excluded: int = 0
    # 저장소가 말하는 쓰는 양 (df · quota) - 지금과, 스캔을 끝낸 때. 그 계정만의 값을 알 때만 (`_current_kb`).
    current_kb: Optional[int] = None
    then_kb: Optional[int] = None
    ruler: str = "df"                  # 그 값을 말한 것 ("df" · "quota")
    own_files: Optional[int] = None    # df 가 아는 이 계정의 파일 수 (`first_pass.own_files`) - 끝낸 바퀴가 없을 때 쓴다
    path: str = ""
    work_seconds: float = 0.0          # 다음에 잴 때 걸릴 일 어림 (하는 중이면 남은 일)
    # 한 바퀴를 처음부터 다 잴 때 걸릴 일 (`daily_pass` - 하루 한 바퀴 되나) - 지난 바퀴에 실제로 든 시간. 그 값이 없어
    # 다른 계정에서 빌렸거나 하는 중인 첫 바퀴에서 어림했으면 `guessed`.
    full_seconds: float = 0.0
    guessed: bool = False
    borrowed: bool = False             # 다른 계정들의 빠르기로 낸 값이다 (이 계정에서 잰 것이 없다)
    # 하는 중인 바퀴를 시간으로 얼마나 왔나 (0 ~ 1). 모르면 None - 폴더 수로 말한다.
    time_share: Optional[float] = None
    files: Optional[int] = None        # 지난 바퀴에 센 파일 수 - 걸리는 시간은 용량이 아니라 이것으로 정해진다
    stretches: int = 0                 # 지난 바퀴를 몇 번에 나눠 쟀나
    by_day: bool = False               # 지난 바퀴를 낮 시간에 끝냈다 - 그 시간은 이미 낮 세기의 것이다
    order: Optional[int] = None        # 야간 스캔이 몇 번째로 도나 (1부터). 안 돌면 None
    # 이번 바퀴에 끝낸 계정까지 다 세운 차례 (1부터, 경로를 못 본 계정은 None) - 바퀴를 끝낸 계정도 시간이
    # 남으면 다시 돈다 (`daily_pass` 가 이 차례로 모든 계정을 돌려 본다). `urgent` 면 빈 갈래가 먼저 집는다.
    place: Optional[int] = None
    urgent: bool = False
    # 그 순서인 까닭 (`scan_order.REASON_*`) 과, 마지막 스캔 뒤로 사용량이 변한 양.
    reason: Optional[str] = None
    drift_kb: Optional[int] = None
    unavailable_reason: Optional[str] = None
    no_roots: bool = False             # 담기는 위치가 없어 재지 않는 백업 계정 (`nightly_scan.scan_roots`) - 상태는 `UNSEEN`
    backup: bool = False               # 백업 계정 - 바뀐 폴더만 다시 읽는다 (`dir_memo`)
    # 이 계정 크기에 빠져 있는 곳의 수 (`unread.tally`) - 한 번도 재지 않았으면 None
    missing: Optional[unread.Tally] = None

    @property
    def fraction(self) -> float:
        """이번 바퀴를 얼마나 왔나 - 시간으로 (모르면 폴더 수로)."""

        if self.state == DONE:
            return 1.0
        if self.time_share is not None:
            return self.time_share
        return (self.done_dirs / self.total_dirs) if self.total_dirs else 0.0

    @property
    def changed_kb(self) -> Optional[int]:
        """스캔을 끝낸 뒤로 바뀐 양 - 저장소가 말한 값끼리, 그때와 지금. 모르면 None.

        판 .29.5 까지는 `지금 df - 잰 합계` 였다. 두 자는 스캔을 끝낸 순간에도 달라서 (`gap_kb`), 아무것도 안 지운 계정이
        '-5.8 TB' 로 나왔다 (2026-12-30 실기)."""

        if self.current_kb is None or self.then_kb is None:
            return None
        return self.current_kb - self.then_kb

    @property
    def gap_kb(self) -> Optional[int]:
        """파일을 더한 값과 저장소가 말한 값의 차이 (스캔을 끝낸 때) - 눈에 띄게 다를 때만, 아니면 None."""

        said = self.then_kb if self.then_kb is not None else self.current_kb
        if said is None or self.measured_kb is None:
            return None
        gap = self.measured_kb - said
        return gap if abs(gap) > max(GAP_MIN_KB, GAP_SHARE * max(said, self.measured_kb)) else None

    def age_days(self, now: datetime) -> Optional[int]:
        if self.last_completed_at is None:
            return None
        return max(0, (now.date() - self.last_completed_at.date()).days)


@dataclass
class Slot:
    """한 밤에 계정 하나를 재는 칸."""

    account_id: str
    name: str
    start: datetime
    end: datetime
    resumes: bool = False         # 앞 밤에서 이어 온 것
    carries_over: bool = False    # 다음 밤으로 넘어가는 것
    lane: int = 0                 # 몇째 갈래에서 (0부터)
    backup: bool = False          # 백업 계정 (프로젝트가 비운 갈래에서)


@dataclass
class Night:
    opens: datetime
    closes: datetime
    slots: List[Slot] = field(default_factory=list)
    waiting: List[str] = field(default_factory=list)   # 이 밤에 갈래를 못 받는 계정 이름 (다음 밤에)
    holiday: bool = False         # 주말 · 공휴일 한 구간 (밤낮 이어 돈다)

    @property
    def finished(self) -> int:
        return sum(1 for slot in self.slots if not slot.carries_over)


@dataclass
class Overview:
    now: datetime
    running: bool
    pass_started_at: Optional[datetime]  # 이 바퀴에서 처음 잰 때 (아직 잰 것이 없으면 열린 때)
    pass_estimated: bool                # 바퀴 시작이 남긴 값이 아니라 어림인가
    accounts: List[AccountCoverage]
    nights: List[Night]
    finish_at: Optional[datetime]       # 남은 계정을 다 끝낼 어림. 다 끝났으면 None
    beyond: bool                        # MAX_NIGHTS 안에 다 못 채웠다
    # 다 돌아 쉬는 동안만 - 다음 바퀴가 열리는 때. 그때 `nights` · `finish_at` · `queue` 는 다음 바퀴의 것이다.
    next_start: Optional[datetime] = None

    def count(self, state: str) -> int:
        return sum(1 for item in self.accounts if item.state == state)

    @property
    def done_dirs(self) -> int:
        return sum(item.done_dirs for item in self.accounts if item.state != UNSEEN)

    @property
    def total_dirs(self) -> int:
        return sum(item.total_dirs for item in self.accounts if item.state != UNSEEN)

    @property
    def percent(self) -> Optional[int]:
        """모든 계정의 진행률 - 계정마다 한 바퀴에 드는 시간으로 무게를 준다. 잴 계정이 없으면 None
        (100 이던 때는 계정이 하나도 없는 창이 '100% · 다 돌았습니다' 라고 했다, 2027-01)."""

        visible = [item for item in self.accounts if item.state != UNSEEN]
        if not visible:
            return None
        whole = sum(item.full_seconds for item in visible)
        if whole <= 0:
            total = self.total_dirs
            return percent_of(self.done_dirs / total) if total else 100
        return percent_of(sum(item.fraction * item.full_seconds for item in visible) / whole)

    @property
    def queue(self) -> List[AccountCoverage]:
        """야간 스캔이 돌 계정들, 도는 순서대로 - 이번 바퀴에 남은 계정과, 이미 끝냈지만
        그 뒤로 많이 변했거나 너무 오래돼 다시 재는 계정. 다 돌아 쉬는 동안에는 다음 바퀴 - 모든 계정."""

        return sorted(
            (item for item in self.accounts if item.order is not None),
            key=lambda item: item.order,
        )

    @property
    def remaining(self) -> List[AccountCoverage]:
        """**이번 바퀴에** 남은 계정들 (도는 순서대로). 다시 재는 계정은 세지 않는다 -
        '한 바퀴' 는 모든 계정을 한 번씩 본 것이다."""

        return [item for item in self.queue if item.state in (DOING, WAITING)]

    @property
    def stalest(self) -> Optional[AccountCoverage]:
        """가장 오래 못 본 계정 - 한 번도 못 끝낸 계정이 있으면 그것."""

        candidates = [item for item in self.accounts if item.state != UNSEEN]
        if not candidates:
            return None
        never = [item for item in candidates if item.last_completed_at is None]
        if never:
            return never[0]
        return min(candidates, key=lambda item: item.last_completed_at)


def time_by_account(overview: Optional["Overview"]) -> "tuple[List[tuple], float]":
    """계정마다 이번 바퀴에 든 시간과 모두 다 재는 데 드는 시간 `([(계정, 초), ...], 초)` - `percent` 를 조각으로 나눈 것이다.
    시간을 모르면 디렉터리 수로."""

    visible = [item for item in (overview.accounts if overview is not None else ()) if item.state != UNSEEN]
    whole = sum(item.full_seconds for item in visible)
    if whole <= 0:
        return [(item, item.done_dirs) for item in visible], sum(item.total_dirs for item in visible)
    return [(item, item.fraction * item.full_seconds) for item in visible], whole


def percent_text(overview: Optional["Overview"]) -> str:
    """한 바퀴 몇 % - 잴 계정이 없으면 '-'."""

    percent = overview.percent if overview is not None else None
    return i18n.t("common.none") if percent is None else f"{percent}%"


def percent_of(share: float) -> int:
    """화면의 % - 100 은 다 끝난 것만, 0 은 아무것도 안 한 것만 (99.7% 를 100% 라 하면 '남은 1개' 와 어긋난다)."""

    if share <= 0 or share >= 1:
        return 100 if share >= 1 else 0
    return min(99, max(1, int(round(100 * share))))


def build(
    snapshot,
    config,
    latest_samples: Optional[Dict[str, object]] = None,
    now: Optional[datetime] = None,
) -> Overview:
    """스캔 상태(`nightly_scan.get_status_snapshot`)와 최신 표본으로 현황을 낸다.

    `now` 는 현지 시각(naive) - 시간창이 현지 시각으로 돈다."""

    now = now or datetime.now()
    latest_samples = latest_samples or {}
    settings = config.settings
    by_id = {account.account_id: account for account in config.accounts}
    entries = [entry for entry in snapshot.accounts if entry.account_id in by_id]
    from . import health, nightly_scan

    rootless = {account.account_id for account in config.accounts if nightly_scan.scan_roots(account) == []}

    def moment(stamp) -> Optional[datetime]:
        return scan_window.local_time_of(stamp) if stamp else None

    stored_start = moment(getattr(snapshot, "pass_started_at", None))
    lasts = [moment(entry.last_completed_at) for entry in entries
             if not entry.unavailable_reason and entry.account_id not in rootless]
    completions = [stamp for stamp in lasts if stamp is not None]
    pass_start = stored_start or (min(completions) if completions else None)
    since, ended = _last_whole(lasts, stored_start, moment(getattr(snapshot, "pass_previous_at", None)), settings)
    opens = opening_after(ended, settings) if ended is not None else None
    resting = opens is not None and now < opens
    if not resting:
        since = pass_start

    # 밤의 예고다 - 백업 계정은 걸 프로젝트가 없을 때 (`scan_order` 의 '낮은 백업 위주').
    later_ids = {account.account_id for account in config.accounts if health.looks_like_backup(account)}
    accounts = [
        _coverage(entry, by_id[entry.account_id], since, latest_samples.get(entry.account_id),
                  entry.account_id in rootless, entry.account_id in later_ids)
        for entry in entries
    ]
    _fill_work(accounts, entries, settings)

    queue = _queue(accounts, entries, latest_samples, settings, now, later_ids, whole=resting)
    for position, item in enumerate(queue, start=1):
        item.order = position
    due = {item.account_id for item in queue if resting or item.state in (DOING, WAITING)}

    # 시간창 안인데 스캔이 돌고 있지 않으면 이 밤의 실행은 이미 끝났다(다 돌았거나
    # 누가 멈췄다) - 남은 일은 다음 밤부터다.
    nights, beyond = _schedule(
        queue, [by_id[item.account_id] for item in queue], later_ids, now, settings,
        skip_current=not snapshot.is_running)
    # 한 바퀴가 끝나는 때는 **그 바퀴에 남은 계정**이 끝나는 때다. 다시 재는 계정은
    # 그 앞에서 밤 시간을 쓸 뿐 바퀴의 끝을 정하지 않는다.
    ends = [
        slot.end for night in nights for slot in night.slots
        if slot.account_id in due and not slot.carries_over
    ]
    finish_at = max(ends) if ends and not beyond else None

    return Overview(
        now=now,
        running=bool(snapshot.is_running),
        pass_started_at=_began(accounts, since) or (
            max(stored_start, opens) if stored_start is not None and opens is not None else pass_start),
        pass_estimated=stored_start is None,
        accounts=accounts,
        nights=nights,
        finish_at=finish_at,
        beyond=beyond,
        next_start=opens if resting else None,
    )


# -- 바퀴의 끝과 시작 ---------------------------------------------------------

def _last_whole(lasts: List[Optional[datetime]], start: Optional[datetime], previous: Optional[datetime],
                settings) -> "tuple[Optional[datetime], Optional[datetime]]":
    """마지막으로 다 돈 바퀴의 `(시작, 끝난 때)` - 없으면 `(None, None)`. 시작을 모르면 None (그때는 끝낸 적이 있으면 그 바퀴에
    끝낸 것이다).

    `lasts` 는 볼 수 있는 계정마다 마지막으로 끝낸 때, `start` 는 남긴 바퀴 시작. 앞 바퀴가 다 돌았을 때 그것이 이 바퀴의
    시작이 되므로(`nightly_scan.advance_pass`), 그보다 먼저 끝낸 계정이 있으면 바퀴를 넘긴 것이다. 스캔은 끝날 때 한 번만
    넘긴다 - 마지막 계정이 끝나고 이름 목록 · 요약을 쓰는 동안은 아직이다."""

    known = [last for last in lasts if last is not None]
    if not known:
        return None, None
    if len(known) == len(lasts):
        if start is not None and all(last > start for last in known):
            return start, max(known)
        if len({scan_window.cycle_of(last, settings) for last in known}) == 1:
            return None, max(known)
    if start is None or (previous is None and all(last >= start for last in known)):
        return None, None
    return previous, max((last for last in known if last <= start), default=start)


def opening_after(moment: datetime, settings) -> datetime:
    """`moment` 뒤로 처음 열리는 시간창의 시작 - 그때 열려 있던 창은 치지 않는다 (한 창에 두 번 재지 않는다)."""

    return next(opens for opens, _closes in windows(
        moment, settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour,
        scan_window.weekend_through(settings)) if opens > moment)


def _began(accounts: List[AccountCoverage], since: Optional[datetime]) -> Optional[datetime]:
    """이 바퀴에서 처음 잰 때 (아직 잰 것이 없으면 None). 남긴 시작은 앞 바퀴를 다 돈 때다 - 새벽 1시 25분을 '바퀴 시작'
    이라 했는데 그때부터 밤 22시까지는 아무것도 재지 않았다."""

    stamps = [item.period_start if item.state == DONE else item.working_started_at
              for item in accounts if item.state in (DONE, DOING)]
    first = min((stamp for stamp in stamps if stamp is not None), default=None)
    return first if first is None or since is None else max(first, since)


# -- 계정마다 ---------------------------------------------------------------

def _coverage(entry, account, pass_start, sample, no_roots: bool = False, backup: bool = False) -> AccountCoverage:
    last = scan_window.local_time_of(entry.last_completed_at) if entry.last_completed_at else None
    in_progress = bool(entry.baseline_total) and entry.baseline_done < entry.baseline_total
    if entry.unavailable_reason or no_roots:
        state = UNSEEN
    elif in_progress:
        state = DOING
    elif last is not None and (pass_start is None or last > pass_start):
        state = DONE
    else:
        state = WAITING

    current = _current_kb(sample, account)
    item = AccountCoverage(
        account_id=entry.account_id,
        name=entry.account_name,
        state=state,
        last_completed_at=last,
        period_start=scan_window.local_time_of(entry.current_started_at) if entry.current_started_at else None,
        period_end=scan_window.local_time_of(entry.current_finished_at) if entry.current_finished_at else None,
        working_started_at=(
            scan_window.local_time_of(entry.working_started_at) if entry.working_started_at else None
        ),
        measured_kb=entry.current_measured_kb,
        change_kb=scan_digest.account_change(entry),
        previous_kb=getattr(entry, "previous_measured_kb", None),
        change_excluded=len(getattr(entry, "delta_excluded", None) or []),
        current_kb=current,
        then_kb=getattr(entry, "used_kb_at_scan", None) if current is not None else None,
        ruler="quota" if getattr(sample, "quota_used_kb", None) is not None else "df",
        path=account.path or "",
        own_files=None if getattr(account, "backup_roots", None) else first_pass.own_files(sample, account.path),
        unavailable_reason=entry.unavailable_reason,
        no_roots=no_roots,
        backup=backup,
        missing=unread.tally(entry, account.path) if last is not None or in_progress else None,
    )
    if state == DONE:
        item.done_dirs = item.total_dirs = entry.current_dirs
    elif state == DOING:
        item.done_dirs, item.total_dirs = entry.baseline_done, entry.baseline_total
    else:
        item.total_dirs = entry.current_dirs
        item.estimated_total = True
    return item


def _current_kb(sample, account) -> Optional[int]:
    """그 계정만의 '지금 쓰는 양'. 모르면 None.

    df 의 사용량은 **파일시스템 전체**의 값이라(README 의 df 안내), 계정 경로가 그
    파일시스템의 마운트 지점일 때만 계정의 값이다. quota 를 쓰면 그것이 계정의 값이다.
    잰 합계와 견줄 수 없는 값을 견주면 "그 뒤 10TB 늘었다" 같은 거짓이 나온다. 담기는 위치 아래만 재는 백업 계정도
    견주지 않는다 - 잰 것은 계정의 한 부분이다."""

    if sample is None or not getattr(sample, "ok", False) or getattr(account, "backup_roots", None):
        return None
    if getattr(sample, "quota_used_kb", None) is not None:
        return sample.quota_used_kb
    mount = (getattr(sample, "mount_point", None) or "").rstrip("/")
    if mount and mount == (account.path or "").rstrip("/"):
        return sample.used_kb
    return None


def _spanned_seconds(start: datetime, end: datetime, settings) -> float:
    """바퀴를 처음 잰 때부터 마지막으로 잰 때까지 가운데 스캔 시간에 든 초 - 폴더마다 든 시간을 모를 때의 어림."""

    whole = max(60.0, (end - start).total_seconds())
    if whole <= ONE_SITTING:
        return whole
    inside = 0.0
    for opens, closes in windows(start, settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour,
                                 scan_window.weekend_through(settings)):
        if opens >= end:
            break
        inside += (min(closes, end) - opens).total_seconds()
    return inside or whole


def _fill_work(accounts: List[AccountCoverage], entries, settings) -> None:
    """한 바퀴에 걸릴 시간과 남은 일 (초) - 지난 바퀴에 실제로 든 시간으로 (`pass_time`). 끝낸 바퀴가 없는 계정은
    다른 계정들이 파일 하나에 쓴 시간 x 이 계정의 파일 수로, 파일 수를 모르면 다른 계정들의 가운데 값을 빌린다. 백업의
    빠르기는 빌려주지 않는다 - 바뀐 폴더만 다시 읽어, 센 파일로 나누면 터무니없이 빠르다 (2026-12-31).

    판을 바꾼 직후에는 옛 판이 남긴 결과 파일이라 그 시간이 없다 - 새 판이 다시 쓸 때까지 (`setup_cron.csh` 의 준비 ·
    다음 수집) 잰 기간으로 어림한다."""

    by_id = {entry.account_id: entry for entry in entries}
    clocks = {}
    for item in accounts:
        entry = by_id[item.account_id]
        whole, spent, left = pass_time.clock_of(entry)
        item.guessed = not whole or bool(getattr(entry, "pass_rough", False))
        if not whole and item.period_start is not None and item.period_end is not None:
            whole = _spanned_seconds(item.period_start, item.period_end, settings)
        clocks[item.account_id] = (whole, spent, left)
    measured = [whole for whole, _spent, _left in clocks.values() if whole]
    dirs = [entry.current_dirs for entry in entries if entry.current_dirs]
    borrowed = median(measured) if measured else FALLBACK_SECONDS
    paces = [clocks[item.account_id][0] / files for item, files in (
        (item, getattr(by_id[item.account_id], "current_files", None)) for item in accounts if not item.backup)
             if clocks[item.account_id][0] and files]
    for item in accounts:
        entry = by_id[item.account_id]
        whole, spent, left = clocks[item.account_id]
        item.files = getattr(entry, "current_files", None)
        item.stretches = int(getattr(entry, "pass_stretches", 0) or 0)
        item.by_day = item.period_end is not None and not scan_window.is_within_window(
            item.period_end, settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour,
            scan_window.weekend_through(settings))
        if item.state == DOING and left is not None and spent + left > 0:
            item.time_share = spent / (spent + left)
            whole = whole or spent + left        # 첫 바퀴 - 지금까지의 빠르기로
        item.borrowed = not whole
        item.full_seconds = whole or (median(paces) * item.own_files if paces and item.own_files else borrowed)
        # 이번 바퀴에 끝낸 계정도 그 뒤로 많이 변했으면 다시 잰다 (`_queue`) - 그때도 지난번만큼
        item.work_seconds = item.full_seconds
        if item.state == DOING:
            item.work_seconds = left if left is not None else item.full_seconds * (1.0 - item.fraction)
        elif item.state == WAITING and not item.total_dirs:
            item.total_dirs = int(median(dirs)) if dirs else FALLBACK_DIRS


def _queue(accounts: List[AccountCoverage], entries, latest_samples, settings,
           now: datetime, later_ids=frozenset(), whole: bool = False) -> List[AccountCoverage]:
    """야간 스캔이 돌 계정들, 도는 순서대로 (`scan_order` - 야간 스캔과 같은 규칙).

    이번 바퀴에 아직인 계정은 모두 들고, 이미 끝낸 계정은 **그 뒤로 많이 변했거나
    상한을 넘겨 못 봤을 때만** 든다 (야간 스캔은 시간이 남으면 나머지도 오래된
    순으로 돌지만, 그것까지 예고하지는 않는다). `whole` 이면 다 돌고 쉬는 동안이라 다음 바퀴 - 모든 계정이 든다.
    경로를 못 본 계정은 빠진다."""

    by_id = {entry.account_id: entry for entry in entries}
    candidates = []
    for index, item in enumerate(accounts):
        if item.state == UNSEEN:
            continue
        entry = by_id[item.account_id]
        sample = latest_samples.get(item.account_id)
        item.drift_kb = scan_order.drift_kb(sample, getattr(entry, "used_kb_at_scan", None))
        candidates.append(scan_order.Candidate(
            account_id=item.account_id,
            index=index,
            in_progress=item.state == DOING,
            last_completed_at=item.last_completed_at,
            drift_kb=item.drift_kb,
            threshold_kb=notable.growth_threshold_kb(item.measured_kb, settings),
            tier=getattr(sample, "overall_tier", None) or tiers.UNKNOWN,
            later=item.account_id in later_ids,
        ))
    queue = []
    # 밤의 예고 - 야간 스캔과 같이 프로젝트가 늘 먼저 (`nightly_scan.strict_shift`)
    from . import nightly_scan

    strict = nightly_scan.strict_shift(False, settings)
    ranked = scan_order.order(candidates, now, settings.detail_scan_max_age_days, strict)
    for place, (candidate, reason) in enumerate(ranked, 1):
        item = accounts[candidate.index]
        item.place = place
        item.urgent = scan_order.urgent(reason, candidate.last_completed_at, now)
        again = reason in (scan_order.REASON_CHANGED, scan_order.REASON_OVERDUE)
        if whole or item.state in (DOING, WAITING) or again:
            item.reason = reason
            queue.append(item)
    return queue


# -- 밤 일정 ----------------------------------------------------------------

def windows(now: datetime, start_hour: int, end_hour: int, weekend: bool = False):
    """`now` 부터 차례로 올 시간창 `(열림, 닫힘)`. 창 안이면 첫 창은 `now` 부터.

    `weekend` 면 금요일 밤 창이 월요일 아침까지 이어지고 토·일 밤 창은 따로 없다
    (`scan_window.weekend_block`) - 고른 공휴일도 같다 (`scan_window.DaysOff`)."""

    length = timedelta(hours=(end_hour - start_hour) % 24 or 24)
    # 쉬는 날 덩어리 안이면 그 덩어리가 열린 날부터 (공휴일이 이어지면 사흘보다 길다).
    current = scan_window.weekend_block(now, start_hour, end_hour, weekend)
    day = (current[0] if current is not None else now - timedelta(days=1)).date()
    while True:
        opens = datetime.combine(day, datetime.min.time()).replace(hour=start_hour)
        closes = opens + length
        day += timedelta(days=1)
        if weekend:
            block = scan_window.weekend_block(opens, start_hour, end_hour, weekend)
            if block is not None:
                if opens != block[0]:
                    continue   # 토·일 밤 - 금요일 밤 창에 들었다
                closes = block[1]
        if closes <= now:
            continue
        yield max(opens, now), closes


def next_windows(now: datetime, settings, skip_current: bool = False):
    """앞으로 스캔이 돌 시간창 `(열림, 닫힘, 주말 · 공휴일인가)` 을 차례로.

    `skip_current` 면 지금 열려 있는 시간창은 건너뛴다 (그 밤의 실행이 이미 끝났다)."""

    start_hour, end_hour = settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour
    weekend = scan_window.weekend_through(settings)
    upcoming = windows(now, start_hour, end_hour, weekend)
    if skip_current:
        later = (window for window in upcoming if window[0] > now)
        # 주말 덩어리 안에서는 도는 것이 없어도 그 주말이 끝난 것이 아니다 - 다음 start_hour
        # 에 cron 이 다시 떠 남은 계정을 잇는다 (닫히기 전이면).
        block = scan_window.weekend_block(now, start_hour, end_hour, weekend)
        if block is not None:
            restart = now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
            if restart <= now:
                restart += timedelta(days=1)
            if restart < block[1]:
                later = itertools.chain([(restart, block[1])], later)
        upcoming = later
    for opens, closes in upcoming:
        holiday = scan_window.weekend_block(opens, start_hour, end_hour, weekend) is not None
        yield opens, closes, holiday


def window_lanes(settings, holiday: bool) -> "tuple[int, int]":
    """그 창의 `(갈래 수, 한 볼륨에 몇 개까지)` - 설정 그대로 (`nightly_scan` 과 같은 규칙)."""

    from . import nightly_scan

    nightly = max(1, int(getattr(settings, "nightly_parallel_accounts", 1) or 1))
    lanes = int(getattr(settings, "weekend_parallel_accounts", nightly) or nightly) if holiday else nightly
    return max(1, lanes), nightly_scan.night_per_volume(settings, False, holiday)


def _schedule(queue, accounts, later_ids, now, settings, skip_current=False):
    """남은 계정을 밤 시간창에 채운다 (`night_plan` - 실제 스캔과 같은 줄). `(밤들, 넘쳤나)`.

    백업은 프로젝트가 비운 갈래에서 (`night_plan.fill(then=)`). 그 창에 이미 끝낸 계정은 다음 창으로 - 한 창(휴일이면 한
    구간)에 두 번 재지 않는다 (`nightly_scan._skip_done_tonight`). 예전에는 토요일에 이미 다 끝낸 아홉을 '오늘 밤' 이라 했다.
    잴 것이 없는 창은 밤으로 치지 않는다."""

    from . import nightly_scan

    works = [night_plan.Work(item.account_id, item.name, item.work_seconds, backup=item.account_id in later_ids)
             for item in queue]
    projects = [work for work in works if not work.backup]
    backups = [work for work in works if work.backup]
    urgent = {item.account_id for item in queue if item.urgent}
    volumes = nightly_scan.volumes_of(accounts) if accounts else {}
    nights: List[Night] = []
    if not works:
        return nights, False
    # 사람이 지금 다시 재는 것은 창과 상관없이 돌고 있다
    measured = {item.account_id: scan_window.cycle_of(item.last_completed_at, settings) for item in queue
                if item.last_completed_at is not None and (skip_current or item.state != DOING)}
    for opens, closes, holiday in next_windows(now, settings, skip_current):
        if len(nights) >= MAX_NIGHTS:
            return nights, True
        cycle = scan_window.cycle_of(opens, settings)
        held = [work for work in (*projects, *backups) if measured.get(work.account_id) == cycle]
        projects = [work for work in projects if work not in held]
        backups = [work for work in backups if work not in held]
        if not projects and not backups:
            projects = [work for work in held if not work.backup]
            backups = [work for work in held if work.backup]
            continue
        lanes, per_volume = window_lanes(settings, holiday)
        plan = night_plan.fill(opens, closes, projects, volumes, lanes, per_volume, backups, urgent)
        nights.append(Night(
            opens, closes, holiday=holiday, waiting=[work.name for work in plan.waiting],
            slots=[Slot(turn.account_id, turn.name, turn.start, turn.end, resumes=turn.resumes,
                        carries_over=not turn.finished, lane=turn.lane, backup=turn.backup)
                   for turn in plan.turns]))
        left = plan.left_works()
        urgent.update(work.account_id for work in left if work.resumes)
        left += held
        projects = [work for work in left if not work.backup]
        backups = [work for work in left if work.backup]
        if not projects and not backups:
            return nights, False
    return nights, False  # pragma: no cover - 시간창은 끝없이 온다


# -- 화면에 쓸 글 (Qt 없음 - 시험할 수 있게) -------------------------------------

# 마지막 완료가 이만큼 지나면 '오래됨' 으로 칠한다.
STALE_DAYS = 7


def day_text(moment: datetime) -> str:
    """`10/28(화)`"""

    weekdays = i18n.t("overview.weekdays").split(",")
    return i18n.t("overview.day", month=moment.month, day=moment.day,
                  weekday=weekdays[moment.weekday()])


def when_text(moment: datetime) -> str:
    """`10/28(화) 새벽` - 어림이라 분까지 말하지 않는다."""

    hour = moment.hour
    key = ("overview.part.dawn" if hour < 6 else "overview.part.morning" if hour < 12
           else "overview.part.afternoon" if hour < 20 else "overview.part.evening")
    return f"{day_text(moment)} {i18n.t(key)}"


def clock(moment: datetime) -> str:
    return moment.strftime("%H:%M")


NEAR_NIGHTS = {0: "overview.night.tonight", 1: "overview.night.tomorrow", 2: "overview.night.day_after"}


def night_name(night: Night, now: datetime) -> str:
    """`지금` / `오늘 밤` / `내일 밤` / `모레 밤` / `10/30(목) 밤`."""

    if night.opens <= now:
        return i18n.t("overview.night.now")
    key = NEAR_NIGHTS.get((night.opens.date() - now.date()).days)
    if key:
        return i18n.t(key)
    return i18n.t("overview.night.other", day=day_text(night.opens))


def next_start_text(overview: "Overview") -> str:
    """다 돌아 쉬는 동안 - 다음 바퀴가 열리는 때 `오늘 밤 22:00` · `1/4(월) 22:00`. 바퀴가 도는 중이면 빈 글."""

    opens = overview.next_start
    if opens is None:
        return ""
    key = NEAR_NIGHTS.get((opens.date() - overview.now.date()).days)
    return f"{i18n.t(key) if key else day_text(opens)} {clock(opens)}"


def night_label(night: Night, now: datetime) -> str:
    """밤 칸의 제목 - `오늘 밤 · 10/26(일)`, 먼 밤은 `10/30(목) 밤`, 하는 중이면 `지금 · 06:00 까지`."""

    if night.opens <= now:
        return i18n.t("overview.night.now_label", end=clock(night.closes))
    near = (night.opens.date() - now.date()).days in NEAR_NIGHTS
    return f"{night_name(night, now)} · {day_text(night.opens)}" if near else night_name(night, now)


def scope_text(overview: "Overview") -> str:
    """'완료 일정' 위의 한 줄 - 이번 바퀴에 무엇이 남았나, 다 돌았으면 다음 바퀴는 언제 (휴일 구간이라 오늘 밤이 아니면 그
    까닭도). 할 말이 없으면 빈 글."""

    done = overview.count(DONE)
    if not overview.nights or not done:
        return ""
    if overview.next_start is None:
        return i18n.t("overview.schedule.scope", left=len(overview.remaining), done=done)
    waits = overview.next_start - overview.now >= timedelta(days=1)
    return i18n.t("overview.schedule.scope_stretch" if waits else "overview.schedule.scope_next",
                  when=next_start_text(overview))


def color_order(config) -> List[str]:
    """계정 색을 나눠 줄 차례 - 설정에 적힌 차례, 프로젝트부터 (`theme.account_colors`). 홈과 현황이 같이 써서
    같은 계정은 어디서나, 어느 밤에나 같은 색이다."""

    from . import config as config_module, health

    accounts = config_module.enabled_accounts(config)
    return [account.account_id for account in sorted(accounts, key=lambda account: health.looks_like_backup(account))]


def night_chips(night: Night) -> "List[tuple]":
    """그 밤의 요약 알약 `(글, 종류, 툴팁)` - 끝나는 것 · 다음 밤으로 넘어가는 것 · 갈래를 못 받는 것."""

    done = [slot.name for slot in night.slots if not slot.carries_over]
    carried = [slot.name for slot in night.slots if slot.carries_over]
    chips = [(i18n.t("overview.night.chip.done", count=len(done)), "tier_normal", ", ".join(done)) if done
             else (i18n.t("overview.night.chip.none"), "soft", "")]
    if carried:
        chips.append((i18n.t("overview.night.chip.carry", count=len(carried)), "tier_warn", ", ".join(carried)))
    if night.waiting:
        chips.append((i18n.t("overview.night.chip.waiting", count=len(night.waiting)), "tier_alert",
                      i18n.t("overview.night.chip.waiting_tip", names=", ".join(night.waiting))))
    return chips


def slot_chip(slot: Slot) -> "tuple[str, str]":
    """그 밤에 끝나나 `(글, 알약 종류)`."""

    if slot.carries_over:
        return i18n.t("overview.slot.chip_carry"), "tier_warn"
    return i18n.t("overview.slot.chip_done"), "tier_normal"


def slot_text(slot: Slot) -> str:
    if slot.carries_over:
        return i18n.t("overview.slot.carry", start=clock(slot.start))
    return i18n.t("overview.slot.span", start=clock(slot.start), end=clock(slot.end))


def slot_name(slot: Slot) -> str:
    return i18n.t("overview.slot.resumed", name=slot.name) if slot.resumes else slot.name


def age_text(item: AccountCoverage, now: datetime) -> "tuple[str, str]":
    """마지막 완료가 언제였나 `(글, 알약 종류)`."""

    days = item.age_days(now)
    if days is None:
        return i18n.t("overview.age.never"), "stale"
    if days == 0:
        return i18n.t("overview.age.today"), "done"
    if days == 1:
        return i18n.t("overview.age.yesterday"), "done"
    if days == 2:
        return i18n.t("overview.age.two_days"), "soft"
    return i18n.t("overview.age.days", days=days), ("stale" if days >= STALE_DAYS else "soft")


# 마지막 완료가 며칠 됐나 -> 알약 색 (현황 쪽의 '마지막 완료' 칸). 하루 한 바퀴가 바람이라 하루까지 초록이다.
AGE_LEVELS = ((1, "tier_normal"), (3, "tier_warn"), (STALE_DAYS - 1, "tier_alert"))


def age_level(last_completed_at: Optional[datetime], now: datetime) -> "tuple[str, str]":
    """마지막 완료 `(글, 알약 종류)` - 오래될수록 초록 · 노랑 · 주황 · 빨강 (2026-12-24 사용자 "완료 일정에도 색상
    구분 · 마지막 완료일이 전부 다 오래되었음"). 홈의 알약(`age_text`)은 예전 그대로 - 거기는 자료를 얼마나 믿나다."""

    if last_completed_at is None:
        return i18n.t("overview.age.never"), "tier_emergency"
    days = max(0, (now.date() - last_completed_at.date()).days)
    text = {0: "overview.age.today", 1: "overview.age.yesterday", 2: "overview.age.two_days"}.get(days)
    kind = next((kind for limit, kind in AGE_LEVELS if days <= limit), "tier_emergency")
    return i18n.t(text) if text else i18n.t("overview.age.days", days=days), kind


def span_text(start: Optional[datetime], end: Optional[datetime]) -> str:
    if start is None:
        return i18n.t("common.none")
    head = start.strftime("%m/%d %H:%M")
    if end is None:
        return head
    tail = end.strftime("%H:%M") if end.date() == start.date() else end.strftime("%m/%d %H:%M")
    return f"{head} ~ {tail}"


def period_text(item: AccountCoverage) -> str:
    """보여 주는 결과를 잰 기간. 하는 중이면 이번 세대를 처음 잰 때부터."""

    if item.state == DOING and item.working_started_at is not None:
        return i18n.t("overview.period.doing", start=item.working_started_at.strftime("%m/%d %H:%M"))
    return span_text(item.period_start, item.period_end)


def unseen_texts(item: AccountCoverage) -> "tuple[str, str]":
    """`못 봄` 인 계정의 `(상태, 까닭)` - 경로를 못 봤나, 담기는 위치가 없어 재지 않나."""

    if item.no_roots:
        return i18n.t("night.result.no_roots"), i18n.t("night.why_short.no_roots")
    return i18n.t("overview.progress.unseen"), i18n.t("overview.next.unseen")


def progress_text(item: AccountCoverage) -> str:
    if item.state == UNSEEN:
        return unseen_texts(item)[0]
    if item.state == WAITING and item.estimated_total:
        return i18n.t("overview.progress.estimated", total=item.total_dirs)
    return f"{item.done_dirs} / {item.total_dirs}"


def size_text(item: AccountCoverage) -> str:
    """잰 합계, 스캔을 끝낸 뒤 바뀐 양을 알면 함께. 저장소가 말하는 값이 눈에 띄게 다르면 그 값도 따로 -
    까닭은 `size_gap` 이 툴팁에."""

    if item.measured_kb is None:
        return i18n.t("common.none")
    text = formatting.format_kb(item.measured_kb)
    if item.changed_kb is not None:
        text = i18n.t("overview.size.since", measured=text, delta=formatting.format_kb_delta(item.changed_kb))
    if item.gap_kb is not None:
        text = i18n.t("overview.size.with_df", size=text, ruler=item.ruler,
                      current=formatting.format_kb(item.current_kb))
    return text


def size_gap(item: AccountCoverage) -> List[str]:
    """파일을 더한 값과 저장소가 말한 값이 왜 다른가 - 크기 칸의 툴팁. 비슷하면 빈 것."""

    gap = item.gap_kb
    if gap is None:
        return []
    said = item.then_kb if item.then_kb is not None else item.current_kb
    words = dict(gap=formatting.format_kb(abs(gap)), ruler=item.ruler, said=formatting.format_kb(said),
                 measured=formatting.format_kb(item.measured_kb))
    if gap < 0:
        return [i18n.t("overview.size.gap_less", **words), i18n.t("overview.size.why_less")]
    lines = [i18n.t("overview.size.gap_more", **words)]
    mounts = paths.mounts_under(item.path)
    if mounts:
        names = [mount[len(item.path.rstrip("/")) + 1:] for mount in mounts[:GAP_NAMES]]
        more = len(mounts) - len(names)
        lines.append(i18n.t("overview.size.why_mounts", count=len(mounts), ruler=item.ruler,
                            names=", ".join(names) + (f" +{more}" if more else "")))
    lines.append(i18n.t("overview.size.why_more"))
    return lines


def pass_facts(item: AccountCoverage) -> List[str]:
    """크기 칸의 툴팁에 붙이는 줄 - 지난 바퀴에 센 파일 수와 재는 데 실제로 든 시간. 모르면 빈 것. 백업은 그 파일을 다
    읽은 것이 아니다 - 두 수를 나란히 두면 있을 수 없는 빠르기가 된다."""

    if item.guessed or item.period_end is None:
        return []
    return [i18n.t("overview.size.facts_kept" if item.backup else "overview.size.facts",
                   files=formatting.format_count(item.files), need=formatting.length_text(item.full_seconds))]


def next_text(item: AccountCoverage, overview: "Overview") -> str:
    if item.state == DONE and item.order is None:
        return i18n.t("overview.next.done")
    if item.state == UNSEEN:
        return unseen_texts(item)[1]
    for night in overview.nights:
        if any(slot.account_id == item.account_id for slot in night.slots):
            return i18n.t("overview.next.order", night=night_name(night, overview.now), order=item.order)
    return i18n.t("overview.next.later")


def pass_counts_text(overview: "Overview") -> str:
    visible = [item for item in overview.accounts if item.state != UNSEEN]
    return i18n.t(
        "overview.pass.counts", done=f"{overview.done_dirs:,}", total=f"{overview.total_dirs:,}",
        finished=overview.count(DONE), accounts=len(visible),
    )


def started_text(overview: "Overview") -> str:
    if overview.pass_started_at is None:
        return i18n.t("common.none")
    text = when_text(overview.pass_started_at)
    return i18n.t("overview.pass.estimated", when=text) if overview.pass_estimated else text


def finish_label(overview: "Overview") -> str:
    """'완료 예상' 칸의 이름 - 다 돌아 쉬는 동안의 예상은 다음 바퀴의 것이다."""

    when = next_start_text(overview)
    return i18n.t("overview.pass.finish_next", when=when) if when else i18n.t("overview.pass.finish")


def finish_text(overview: "Overview") -> str:
    if not overview.remaining and overview.next_start is None:
        return i18n.t("overview.finish.done")
    if overview.beyond or overview.finish_at is None:
        return i18n.t("overview.finish.beyond", nights=MAX_NIGHTS)
    return i18n.t("overview.finish.value", when=when_text(overview.finish_at), nights=len(overview.nights))


def stalest_text(overview: "Overview") -> "tuple[str, str]":
    """가장 오래 못 본 계정 `(글, 알약 종류)`."""

    item = overview.stalest
    if item is None:
        return i18n.t("common.none"), "soft"
    age, kind = age_text(item, overview.now)
    return i18n.t("overview.stalest.value", name=item.name, age=age), kind


def night_axis(night, start_hour: int, end_hour: int, weekend: bool = False):
    """그 밤의 시간창 전체 (지금 도는 밤이면 열린 때부터) - 막대의 축.

    주말 이어 돌기면 금요일 밤 창이 월요일 아침까지다 - 보통 밤보다 길면 그 길이대로."""

    length = timedelta(hours=(end_hour - start_hour) % 24 or 24)
    if weekend and night.closes - night.opens > length:
        # 금요일 밤부터 이어지는 덩어리 - 그 길이대로 (일요일 22시에 잇는 밤은 보통 밤이다).
        return night.opens, night.closes
    return night.closes - length, night.closes


def home_chip(item: AccountCoverage, overview: "Overview") -> "tuple[str, str, str]":
    """홈 계정 표의 '상세 스캔' 칸 `(알약 글, 알약 종류, 옆 글)`."""

    if item.state == UNSEEN:
        state, why = unseen_texts(item)
        return state, "unseen", why
    if item.state == DOING:
        text = i18n.t("overview.chip.doing", done=item.done_dirs, total=item.total_dirs)
        return text, "doing", next_text(item, overview)
    age, kind = age_text(item, overview.now)
    if item.state == DONE:
        # 이번 바퀴에 끝냈어도 그 뒤로 많이 변했으면 다시 잰다 - 언제인지 옆에 적는다.
        again = next_text(item, overview) if item.order is not None else ""
        return i18n.t("overview.chip.done", age=age), "done", again
    return age, kind, next_text(item, overview)


def tonight_why(item: AccountCoverage, now: datetime) -> str:
    """오늘 밤 목록의 둘째 줄 - 왜 이 순서인가."""

    if item.state == DOING:
        return i18n.t("home.tonight.why_doing", count=max(0, item.total_dirs - item.done_dirs))
    if item.last_completed_at is None:
        return i18n.t("home.tonight.why_never", count=item.total_dirs)
    if item.reason == scan_order.REASON_CHANGED and item.drift_kb is not None:
        return i18n.t("home.tonight.why_changed", delta=formatting.format_kb(item.drift_kb),
                      count=item.total_dirs)
    age, _kind = age_text(item, now)
    return i18n.t("home.tonight.why_old", age=age, count=item.total_dirs)


def finish_detail(overview: "Overview") -> str:
    """끝 예상 타일의 설명 - `남은 3개 · 내일 밤 2개, 모레 밤 1개`.

    가까운 밤들에 끝나는 계정이 없으면 (한 계정이 여러 밤에 걸칠 때) 남은 수만 -
    `남은 3개 · ` 처럼 빈 꼬리를 남기지 않는다."""

    if not overview.remaining:
        return ""
    nights = nights_text(overview)
    if not nights:
        return i18n.t("home.tile.finish_left", count=len(overview.remaining))
    return i18n.t("home.tile.finish_nights", count=len(overview.remaining), nights=nights)


def nights_text(overview: "Overview", shown: int = 3) -> str:
    """`오늘 밤 3개, 내일 밤 4개, 모레 밤 1개` - 밤마다 끝낼 **이번 바퀴의** 계정 수.

    다시 재는 계정(이번 바퀴에 이미 끝냈지만 그 뒤로 많이 변한 것)은 세지 않는다 -
    이 글은 '남은 N개' 옆에 서므로, 세면 "남은 3개 · 오늘 밤 4개" 가 된다."""

    remaining = {item.account_id for item in overview.remaining}
    parts = []
    for night in overview.nights[:shown]:
        count = sum(
            1 for slot in night.slots
            if slot.account_id in remaining and not slot.carries_over
        )
        if count:
            parts.append(i18n.t(
                "home.tile.night_count", night=night_name(night, overview.now), count=count,
            ))
    return ", ".join(parts)

