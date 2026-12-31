"""하루 한 바퀴 되나 - 밤에 프로젝트 한 바퀴, 남은 밤과 낮에 백업 한 바퀴가 되나, 안 되면 무엇을 더.

2026-12-16 사용자 "지금 내가 등록한 걸 꼭 하루 한 바퀴 돌릴 수 있는지 안 되는지, 그럼 자원을
더 투입해야 하는지 볼 것". 상세 스캔 현황 카드가 이것을 그린다.

2026-12-17 사용자 "가장 크고 파일 많은 백업 계정은 낮 동안 천천히, 밤엔 프로젝트 계정이 한 바퀴 다
나오면 그때 백업" · "프로젝트 계정이 x32 여야 한 바퀴가 다 돈다면 부하에 위험한가". 예전 판정은 밤에
프로젝트와 백업을 다 합쳐 '밤만으로 되려면 계정 안 스레드 16 → 32' 를 권했다 - 백업이 큰 탓인데
프로젝트가 모자란 것처럼 읽혔고, 부하 시험(T1216.9)에서 x32 는 x16 보다 빨라지지 않는다 (갈래 하나가
파이썬 한계로 1.3~1.8코어에서 막힌다: 1x16 26.4천/초 · 1x32 21.9천, 7x16 143천 · 7x32 149천).
그래서 둘을 따로 묻는다.

## 어림
- 계정 하나의 한 바퀴 = 지난 바퀴를 재는 데 실제로 든 시간 (`pass_time`) -
  `scan_overview.AccountCoverage.full_seconds`. 근거가 없으면 다른 계정의 중앙값을 빌린다
  (`guessed`). 실제로 돈 밤의 것이라, 한 볼륨에서 둘이 같이 돌아 서로 느려졌으면
  다음 날 어림이 그만큼 늘어난다 - 저절로 맞아진다. (2026-12-24 까지는 디렉터리 하나에 든 시간의
  중앙값 x 디렉터리 수라 몇 시간짜리가 몇 분이었다.)
- 밤은 야간 스캔과 **같은 줄**로 돌려 본다 (`night_plan` - `lane_queue.LaneQueue`): 갈래마다 계정 하나, 빈 갈래가
  다음 계정을 집는다. 걸 프로젝트가 없으면 백업을 (2026-12-30 부터 - 그 전에는 프로젝트가 다 끝난 뒤에야).
  몫 시간 = 마지막 계정이 끝날 때까지.
- **프로젝트**: 밤 시간 / 프로젝트 몫 - 1 이 넘으면 밤마다 프로젝트 한 바퀴.
- **백업**: 백업이 첫 갈래를 받은 때부터 남은 밤 / 밤의 백업 몫 + 낮 시간 / 낮의 백업 몫. 낮은 백업만 센다
  (낮 스캔은 백업 몫이 먼저 - `nightly_scan.off_shift`), 볼륨마다 하나, `daytime_parallel_volumes`
  갈래, 스레드가 밤보다 적은 만큼 느리게 (`daytime_walk_workers / checkpoint_workers`) - 낮은 부하
  안전장치가 쉬게도 하니 넉넉히 잡지 않는다. 1 이 넘으면 하루에 백업 한 바퀴.
- 스레드는 16 까지만 권한다 (`USEFUL_THREADS`) - 그 위는 빨라지지 않고 서버 CPU 만 더 쓴다.

백업 계정은 계정 설정의 담기는 위치 아래만 재므로 (`nightly_scan.scan_roots`), 위치가 없어 재지 않는 백업 계정은
세지 않는다. 판 .18.3 ~ .26.2 는 평일 밤에 백업을 열지 않아 평일 낮만 셌다 - 2026-12-29 사용자 "평일 밤도 장비를 놀게
할 필요 없으니" 로 다시 프로젝트 뒤 남은 밤도 센다.

2026-12-24 사용자 "하루 한 바퀴 되나 부분은 지금 밤 휴일에 걸어 놓은 프로젝트 계정 전부가 어떻게 도느냐가 보여 줘야 함".
판정만으로는 어느 계정이 언제 어느 갈래에서 도는지 몰랐다. 그래서 프로젝트 계정마다 한 줄 (`Row`):
- 다음 창 (도는 중이면 지금 창) - 하다 만 계정은 남은 만큼, 이 창에서 이미 끝낸 계정은 다시 재지 않는다.
- 평일 밤만 이어 돌면 몇 밤째에 끝나나, 그리고 주말 · 공휴일 구간에 끝나나 - 모두 처음부터 잰다고 보고.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from . import config as config_module
from . import formatting, health, i18n, night_plan, nightly_scan, scan_overview, scan_plan, scan_window

VERDICT_NONE = "none"     # 잴 계정이 없다
VERDICT_NIGHT = "night"   # 밤만으로 된다
VERDICT_DAY = "day"       # 낮까지 쳐야 된다
VERDICT_SHORT = "short"   # 하루에 안 된다

# 설정이 올라갈 수 있는 끝 (`config._NUMBER_RANGES` 와 같게).
MAX_SAME_VOLUME = 3
MAX_PARALLEL = 16
# 계정 안 스레드를 이만큼까지만 권한다. 설정은 32 까지 받지만 부하 시험에서 갈래 하나는 16 을 넘으면
# 빨라지지 않았다 (T1216.9: 1x16 26.4천/초 · 1x32 21.9천, 7x16 143천 · 7x32 149천 - 서버 CPU 만 더 씀).
USEFUL_THREADS = 16

SHARE_PROJECT = "project"
SHARE_BACKUP = "backup"

# 평일 밤만 이어 돌 때를 이만큼까지 따라간다 - 넘으면 '그 넘게' 로만.
NIGHTS_AHEAD = 14
# 올릴 것을 권하려면 한 바퀴가 이만큼은 짧아져야 한다 (5%).
WORTH = 0.95


@dataclass
class Lane:
    """몫에서 가장 늦게 끝나는 갈래 - 그 안 계정은 하나씩 돈다."""

    seconds: float
    names: List[str]
    biggest: str               # 그 갈래에서 가장 오래 걸리는 계정
    biggest_seconds: float


@dataclass
class WindowPlan:
    """시간창 하나와, 거기서 프로젝트 계정들이 도는 자리."""

    opens: datetime
    closes: datetime
    holiday: bool              # 주말 · 공휴일 한 구간 (밤낮 이어 돈다)
    lanes: int                 # 설정한 갈래 수
    per_volume: int
    plan: night_plan.Plan
    running: bool = False      # 지금 열려 도는 창

    @property
    def hours(self) -> float:
        return (self.closes - self.opens).total_seconds() / 3600


@dataclass
class Row:
    """밤 · 휴일에 걸리는 프로젝트 계정 하나 - 어느 갈래에서 언제 돌아 끝나나."""

    account_id: str
    name: str
    volume: str
    full_seconds: float                          # 한 바퀴 (처음부터)
    guessed: bool = False
    borrowed: bool = False                       # 다른 계정들의 빠르기로 낸 값이다
    fraction: float = 0.0                        # 이번 바퀴에 잰 몫 (시간으로)
    measured_kb: Optional[int] = None            # 지난 바퀴에 잰 크기 · 센 파일 · 잰 때 · 몇 번에 나눠
    files: Optional[int] = None
    period: Tuple[Optional[datetime], Optional[datetime]] = (None, None)
    stretches: int = 0
    state: str = scan_overview.WAITING
    last_completed_at: Optional[datetime] = None
    unseen: bool = False                         # 지난번에 경로를 못 봤다 - 돌아도 잴 수 없다
    done_at: Optional[datetime] = None           # 이 창에서 이미 끝냈다 (한 창에 두 번 재지 않는다)
    turn: Optional[night_plan.Turn] = None       # 다음 창의 자리 - None 이면 갈래를 못 받는다
    night_number: Optional[int] = None           # 평일 밤만 이어 돌면 몇 밤째에 끝나나 (`NIGHTS_AHEAD` 를 넘으면 None)
    holiday: Optional[night_plan.Turn] = None    # 주말 · 공휴일 구간의 자리 (처음부터 잴 때)


@dataclass
class DailyPass:
    accounts: int = 0
    projects: int = 0
    backups: int = 0
    guessed: int = 0
    work_seconds: float = 0.0      # 계정 다 합친 일 (하나씩 돌면)
    night_hours: float = 0.0
    night_lanes: int = 1
    per_volume: int = 1
    volumes: int = 0
    night_seconds: float = 0.0     # 밤 짜임으로 프로젝트와 백업이 모두 끝날 때까지
    # (몫, 초) - 프로젝트는 밤이 열려 마지막 것이 끝날 때까지, 백업은 첫 갈래를 받아(`backup_from`) 마지막 것이 끝날 때까지
    phase_seconds: List[Tuple[str, float]] = field(default_factory=list)
    backup_from: float = 0.0       # 밤이 열리고 몇 초 뒤에 백업이 첫 갈래를 받나
    day_hours: float = 0.0         # 0 이면 낮 스캔 안 함
    day_lanes: int = 1
    day_seconds: float = 0.0       # 낮 짜임으로 백업 몫 (낮은 백업을 맡는다)
    day_slower: float = 1.0        # 낮이 밤보다 몇 배 느린가 (스레드 비)
    longest: Optional[Lane] = None         # 프로젝트 몫에서 가장 늦게 끝나는 갈래 (프로젝트가 없으면 None)
    levers: List[Tuple[str, str, str]] = field(default_factory=list)   # (열쇠, 글, 툴팁)
    # 프로젝트 계정마다 한 줄 - 다음 창에서 도는 차례대로, 못 도는 것은 아래 (2026-12-24)
    rows: List[Row] = field(default_factory=list)
    next: Optional[WindowPlan] = None      # 다음 창 (도는 중이면 지금 창)
    weeknight: Optional[WindowPlan] = None # 보통 평일 밤 - 모두 처음부터
    holiday: Optional[WindowPlan] = None   # 다음 주말 · 공휴일 구간 - 모두 처음부터 (이어 돌지 않는 설정이면 None)

    @property
    def night_window(self) -> float:
        return self.night_hours * 3600

    @property
    def project_seconds(self) -> float:
        return dict(self.phase_seconds).get(SHARE_PROJECT, 0.0)

    @property
    def backup_seconds(self) -> float:
        return dict(self.phase_seconds).get(SHARE_BACKUP, 0.0)

    @property
    def night_share(self) -> float:
        """밤 하나가 (프로젝트 + 백업) 한 바퀴의 몇 배."""

        if self.night_seconds <= 0:
            return 1.0
        return self.night_window / self.night_seconds

    @property
    def project_share(self) -> float:
        """밤 하나가 프로젝트 한 바퀴의 몇 배 (1 이면 꼭 한 바퀴). 프로젝트가 없으면 1."""

        if self.project_seconds <= 0:
            return 1.0
        return self.night_window / self.project_seconds

    @property
    def left_night_seconds(self) -> float:
        """백업이 첫 갈래를 받은 때부터 밤이 닫힐 때까지."""

        return max(0.0, self.night_window - self.backup_from)

    @property
    def backup_night_share(self) -> float:
        if self.backup_seconds <= 0:
            return 0.0
        return self.left_night_seconds / self.backup_seconds

    @property
    def day_share(self) -> float:
        """낮 하나가 백업 한 바퀴의 몇 배."""

        if self.day_hours <= 0 or self.day_seconds <= 0:
            return 0.0
        return self.day_hours * 3600 / self.day_seconds

    @property
    def backup_share(self) -> float:
        """하루(남은 밤 + 낮)가 백업 한 바퀴의 몇 배. 백업이 없으면 1."""

        if self.backup_seconds <= 0:
            return 1.0
        return self.backup_night_share + self.day_share

    @property
    def share(self) -> float:
        """하루에 한 바퀴의 몇 배 - 프로젝트 · 백업 중 모자란 쪽 (1 이면 꼭 한 바퀴)."""

        return min(self.project_share, self.backup_share)

    @property
    def short_of(self) -> str:
        """모자란 몫 - 프로젝트가 밤에 안 끝나면 프로젝트, 아니면 백업. 다 되면 빈 글."""

        if self.project_share < 1:
            return SHARE_PROJECT
        if self.backup_share < 1:
            return SHARE_BACKUP
        return ""

    @property
    def verdict(self) -> str:
        if not self.accounts:
            return VERDICT_NONE
        if self.night_share >= 1:
            return VERDICT_NIGHT
        if not self.short_of:
            return VERDICT_DAY
        return VERDICT_SHORT

    @property
    def pass_days(self) -> float:
        """모자란 몫의 한 바퀴에 평일 며칠 (프로젝트면 밤 수)."""

        share = self.project_share if self.short_of == SHARE_PROJECT else self.backup_share
        return 1 / share if share > 0 else float("inf")


def _day_hours(settings, cron) -> float:
    """평일 낮 스캔 시간 - 첫 낮 실행부터 밤이 열릴 때까지. 안 하면 0."""

    first = scan_plan.day_first(cron, settings)
    if first is None:
        return 0.0
    start_hour, end_hour = scan_plan.window_hours(settings)
    opens = max(first[0] + first[1] / 60, float(end_hour))
    return max(0.0, (start_hour - opens) % 24)


def _works(accounts, seconds: Dict[str, float], slower: float = 1.0, by_day=frozenset()) -> List[night_plan.Work]:
    """`slower` 는 밤에 잰 시간을 낮 세기로 고칠 때 - 낮에 잰 계정(`by_day`)의 시간은 이미 낮의 것이다."""

    return [night_plan.Work(account.account_id, account.name,
                            seconds[account.account_id] * (1.0 if account.account_id in by_day else slower),
                            backup=health.looks_like_backup(account)) for account in accounts]


def _longest(plan: night_plan.Plan) -> Optional[Lane]:
    turns = plan.last_lane()
    if not turns:
        return None
    biggest = max(turns, key=lambda turn: turn.seconds)
    return Lane(seconds=plan.span, names=[turn.name for turn in turns], biggest=biggest.name,
                biggest_seconds=biggest.seconds)


def build(overview: scan_overview.Overview, config, cron=None) -> DailyPass:
    settings = config.settings
    items = {item.account_id: item for item in overview.accounts}
    seen = {account_id for account_id, item in items.items() if item.state != scan_overview.UNSEEN}
    # 야간 스캔이 부르는 차례대로. 담기는 위치가 없는 백업 계정은 재지 않는다 (`nightly_scan.scan_roots`) -
    # 셀 것도 없다.
    ordered = sorted((account for account in config_module.enabled_accounts(config) if account.account_id in items),
                     key=lambda account: items[account.account_id].place or len(items) + 1)
    accounts = [account for account in ordered
                if account.account_id in seen and nightly_scan.scan_roots(account) != []]
    result = DailyPass()
    if not accounts:
        return result
    seconds = {account.account_id: max(60.0, items[account.account_id].full_seconds)
               for account in accounts}
    volumes = nightly_scan.volumes_of(ordered)
    start_hour, end_hour = scan_plan.window_hours(settings)
    parallel, per_volume = scan_overview.window_lanes(settings, False)
    threads = max(1, int(getattr(settings, "checkpoint_workers", 1)))
    day_threads = max(1, int(getattr(settings, "daytime_walk_workers", 1)))
    backups = [account for account in accounts if health.looks_like_backup(account)]
    projects = [account for account in accounts if not health.looks_like_backup(account)]

    result.accounts = len(accounts)
    result.backups = len(backups)
    result.projects = len(projects)
    result.guessed = sum(1 for account in accounts if items[account.account_id].guessed)
    result.work_seconds = sum(seconds.values())
    result.night_hours = float((end_hour - start_hour) % 24 or 24)
    result.per_volume = per_volume
    result.volumes = len(nightly_scan.group_accounts_by_volume(accounts))

    if projects:
        alone = night_plan.fill(_EPOCH, None, _works(projects, seconds), volumes, parallel, per_volume)
        result.phase_seconds.append((SHARE_PROJECT, alone.span))
        result.longest = _longest(alone)
    plan = night_plan.fill(_EPOCH, None, _works(projects, seconds), volumes, parallel, per_volume,
                           _works(backups, seconds))
    result.night_lanes, result.night_seconds = plan.lanes_used, plan.span
    turns = [turn for turn in plan.turns if turn.backup]
    if turns:
        opens = min(turn.start for turn in turns)
        result.backup_from = (opens - _EPOCH).total_seconds()
        result.phase_seconds.append((SHARE_BACKUP, (max(turn.end for turn in turns) - opens).total_seconds()))

    result.day_hours = _day_hours(settings, cron)
    if result.day_hours and backups:
        # 낮은 백업을 맡는다 - 볼륨마다 하나, 스레드가 적은 만큼 느리게.
        result.day_slower = max(1.0, threads / day_threads)
        by_day = {account_id for account_id, item in items.items() if item.by_day}
        day = night_plan.fill(_EPOCH, None, _works(backups, seconds, result.day_slower, by_day), volumes,
                              max(1, int(getattr(settings, "daytime_parallel_volumes", 1))), 1)
        result.day_seconds = day.span
        result.day_lanes = day.lanes_used
    result.levers = _levers(result, projects, backups, seconds, volumes, settings, parallel, threads, day_threads)
    _follow_projects(result, overview, items, ordered, seconds, volumes, settings)
    return result


# 창이 닫히지 않는다고 보고 한 바퀴의 길이만 낼 때의 시작.
_EPOCH = datetime(2000, 1, 1)


def _follow_projects(result: DailyPass, overview: scan_overview.Overview, items, ordered,
                     seconds: Dict[str, float], volumes: Dict[str, str], settings) -> None:
    """프로젝트 계정 전부를 다음 창 · 평일 밤들 · 주말 구간에 돌려 본다 (`Row`)."""

    projects = [account for account in ordered if not health.looks_like_backup(account)]
    backups = [account for account in ordered
               if health.looks_like_backup(account) and account.account_id in seconds]
    if not projects:
        return
    rows = {}
    for account in projects:
        item = items[account.account_id]
        rows[account.account_id] = Row(
            account_id=account.account_id, name=account.name, volume=volumes.get(account.account_id, ""),
            full_seconds=seconds.get(account.account_id, 0.0), guessed=item.guessed, borrowed=item.borrowed,
            fraction=item.fraction, state=item.state, last_completed_at=item.last_completed_at,
            unseen=item.state == scan_overview.UNSEEN, measured_kb=item.measured_kb, files=item.files,
            period=(item.period_start, item.period_end), stretches=item.stretches)
    runnable = [account for account in projects if not rows[account.account_id].unseen]

    ahead = list(itertools.islice(
        scan_overview.next_windows(overview.now, settings, skip_current=not overview.running), 2 * NIGHTS_AHEAD))
    if not ahead:  # pragma: no cover - 시간창은 끝없이 온다
        return
    opens, closes, holiday = ahead[0]
    lanes, per_volume = scan_overview.window_lanes(settings, holiday)
    cycle = scan_window.cycle_of(opens, settings)
    works = []
    for account in runnable:
        item, row = items[account.account_id], rows[account.account_id]
        if item.last_completed_at is not None and scan_window.cycle_of(item.last_completed_at, settings) == cycle:
            row.done_at = item.last_completed_at     # 한 창에 두 번 재지 않는다 (`_skip_done_tonight`)
            continue
        works.append(night_plan.Work(account.account_id, account.name, max(60.0, item.work_seconds),
                                     resumes=item.state == scan_overview.DOING))
    # 프로젝트가 비운 갈래에서 백업이 이어 돈다 - 그 자리도 갈래 그림에 놓는다.
    then = [work for work in _works(backups, seconds)
            if items[work.account_id].last_completed_at is None
            or scan_window.cycle_of(items[work.account_id].last_completed_at, settings) != cycle]
    urgent = {account.account_id for account in runnable if items[account.account_id].urgent}
    result.next = WindowPlan(opens, closes, holiday, lanes, per_volume,
                             night_plan.fill(opens, closes, works, volumes, lanes, per_volume, then, urgent),
                             running=opens <= overview.now)
    for row in rows.values():
        row.turn = result.next.plan.turn_of(row.account_id)

    fresh = _works(runnable, seconds)
    night_lanes, night_per_volume = scan_overview.window_lanes(settings, False)
    night_opens = next((window[0] for window in ahead if not window[2] and window[0] > overview.now), opens)
    night_opens = night_opens.replace(hour=scan_plan.window_hours(settings)[0], minute=0, second=0, microsecond=0)
    left, behind = fresh, set()
    for number in range(1, NIGHTS_AHEAD + 1):
        night_closes = night_opens + timedelta(hours=result.night_hours)
        plan = night_plan.fill(night_opens, night_closes, left, volumes, night_lanes, night_per_volume, urgent=behind)
        if number == 1:
            result.weeknight = WindowPlan(night_opens, night_closes, False, night_lanes, night_per_volume, plan)
        for turn in plan.finished:
            rows[turn.account_id].night_number = number
        left = plan.left_works()
        behind = {work.account_id for work in left}
        if not left:
            break
        night_opens += timedelta(days=1)

    block = next((window for window in ahead if window[2] and window[0] > overview.now), None)
    if block is not None:
        block_lanes, block_per_volume = scan_overview.window_lanes(settings, True)
        result.holiday = WindowPlan(block[0], block[1], True, block_lanes, block_per_volume, night_plan.fill(
            block[0], block[1], fresh, volumes, block_lanes, block_per_volume))
        for row in rows.values():
            row.holiday = result.holiday.plan.turn_of(row.account_id)

    last = datetime.max
    result.rows = sorted(rows.values(), key=lambda row: (
        row.unseen, row.done_at is not None, row.turn is None, row.turn.start if row.turn else last,
        row.turn.lane if row.turn else 0, items[row.account_id].place or 0))


def _levers(result: DailyPass, projects, backups, seconds, volumes, settings, parallel: int, threads: int,
            day_threads: int):
    """모자란 몫에 무엇을 올리나 - 올려 본 한 바퀴가 실제로 짧아지는 것만 (`night_plan` 으로 돌려 본다)."""

    if result.short_of == SHARE_PROJECT:
        return _project_levers(result, projects, seconds, volumes, parallel, threads)
    if result.short_of == SHARE_BACKUP:
        return _backup_levers(result, backups, settings, day_threads)
    return []


def _project_levers(result: DailyPass, projects, seconds, volumes, parallel: int, threads: int):
    lane = result.longest
    if lane is None:
        return []
    works, base = _works(projects, seconds), result.project_seconds
    levers = []
    room = min(nightly_scan.lane_room(projects, result.per_volume), MAX_PARALLEL)
    tries = [(night_plan.pass_seconds(works, volumes, lanes, result.per_volume), lanes)
             for lanes in range(parallel + 1, room + 1)]
    if tries:
        best = min(span for span, _lanes in tries)
        span, wanted = next(pair for pair in tries if pair[0] <= best * 1.01)   # 같은 효과면 덜 올리는 쪽
        if span < base * WORTH:
            levers.append(("parallel", i18n.t("daily.lever.parallel", old=parallel, new=wanted),
                           i18n.t("daily.lever.parallel_tip", lanes=wanted, old=scan_plan.left_text(base),
                                  need=scan_plan.left_text(span))))
    if result.per_volume < MAX_SAME_VOLUME:
        span = night_plan.pass_seconds(works, volumes, parallel, result.per_volume + 1)
        if span < base * WORTH:
            levers.append(("same_volume",
                           i18n.t("daily.lever.same_volume", old=result.per_volume, new=result.per_volume + 1),
                           i18n.t("daily.lever.same_volume_tip", old=scan_plan.left_text(base),
                                  need=scan_plan.left_text(span))))
    if threads < USEFUL_THREADS:
        levers.append(("threads", i18n.t("daily.lever.threads", old=threads,
                                         new=min(USEFUL_THREADS, threads * 2)),
                       i18n.t("daily.lever.threads_tip", name=lane.biggest,
                              need=scan_plan.left_text(lane.biggest_seconds), hours=f"{result.night_hours:g}")))
    if levers:
        return levers
    if lane.biggest_seconds > result.night_window:
        # 계정 하나가 밤보다 길다 - 계정 하나는 한 프로세스라 무엇을 올려도 그 계정은 안 빨라진다.
        return [("one_account", i18n.t("daily.lever.one_account", name=lane.biggest,
                                       nights=_days(lane.biggest_seconds / max(1.0, result.night_window))),
                 i18n.t("daily.lever.one_account_tip", name=lane.biggest,
                        need=scan_plan.left_text(lane.biggest_seconds), hours=f"{result.night_hours:g}"))]
    return [("resource", i18n.t("daily.lever.resource"),
             i18n.t("daily.lever.resource_tip", names=", ".join(lane.names[:4])))]


def _backup_levers(result: DailyPass, backups, settings, day_threads: int):
    if not result.day_hours:
        return [("day", i18n.t("daily.lever.day"), i18n.t("daily.lever.day_tip"))]
    levers = []
    day_parallel = max(1, int(getattr(settings, "daytime_parallel_volumes", 1)))
    volumes = len(nightly_scan.group_accounts_by_volume(list(backups)))
    if day_parallel < min(volumes, MAX_PARALLEL):
        levers.append(("day_volumes", i18n.t("daily.lever.day_volumes", old=day_parallel,
                                             new=min(volumes, MAX_PARALLEL)),
                       i18n.t("daily.lever.day_volumes_tip")))
    if day_threads < USEFUL_THREADS:
        levers.append(("day_threads", i18n.t("daily.lever.day_threads", old=day_threads,
                                             new=min(USEFUL_THREADS, day_threads * 2)),
                       i18n.t("daily.lever.day_volumes_tip")))
    if not levers:
        levers.append(("backup_days", i18n.t("daily.lever.backup_days", days=_days(result.pass_days)),
                       i18n.t("daily.lever.backup_days_tip")))
    return levers


# -- 글 ----------------------------------------------------------------------

def _moment(at: datetime, near: datetime) -> str:
    """`03:10`, 하루 넘게 떨어졌으면 `12/25(금) 03:10` - 밤 하나 안의 시각에는 날짜가 군더더기다."""

    clock = at.strftime("%H:%M")
    if timedelta(0) <= at - near < timedelta(hours=16):
        return clock
    return f"{scan_overview.day_text(at)} {clock}"


def window_name(window: WindowPlan, now: datetime, first: bool) -> str:
    """`오늘 밤 · 휴일 구간` / `지금 도는 밤` / `평일 밤이면` / `휴일 구간이면`."""

    if not first:
        return i18n.t("daily.window.if_holiday" if window.holiday else "daily.window.if_weeknight")
    name = (i18n.t("daily.window.running") if window.running
            else scan_overview.night_name(scan_overview.Night(window.opens, window.closes), now))
    return i18n.t("daily.window.holiday", name=name) if window.holiday else name


def window_when(window: WindowPlan, first: bool) -> str:
    hours = f"{window.hours:.0f}"
    if first or window.holiday:
        return i18n.t("daily.window.span", opens=f"{scan_overview.day_text(window.opens)} {window.opens:%H:%M}",
                      closes=f"{scan_overview.day_text(window.closes)} {window.closes:%H:%M}", hours=hours)
    return i18n.t("daily.window.span", opens=f"{window.opens:%H:%M}", closes=f"{window.closes:%H:%M}", hours=hours)


def window_chips(daily: DailyPass, window: WindowPlan, now: datetime) -> List[Tuple[str, str, str]]:
    """그 창에서 프로젝트 계정이 몇 개 끝나고, 몇 개가 다음 밤으로 넘어가고, 몇 개가 갈래를 못 받나 `(글, 툴팁, 종류)`."""

    names = {row.account_id: row.name for row in daily.rows}
    turns = [turn for turn in window.plan.turns if turn.account_id in names]
    already = [row.name for row in daily.rows if row.done_at is not None] if window is daily.next else []
    done = [turn for turn in turns if turn.finished]
    carried = [turn.name for turn in turns if not turn.finished]
    waiting = [work.name for work in window.plan.waiting if work.account_id in names]
    count = len(turns) + len(waiting) + len(already)
    chips = []
    if not carried and not waiting:
        last = max((turn.end for turn in turns), default=None)
        when = _moment(last, window.opens) if last is not None else "-"
        chips.append((i18n.t("daily.window.all", count=count, when=when),
                      i18n.t("daily.window.all_tip", count=count), "tier_normal"))
    else:
        chips.append((i18n.t("daily.window.some", count=count, done=len(done) + len(already)),
                      ", ".join(already + [turn.name for turn in done]) or "-", "tier_normal" if done else "soft"))
    if carried:
        chips.append((i18n.t("daily.window.carry", count=len(carried)),
                      i18n.t("daily.window.carry_tip", names=", ".join(carried)), "tier_warn"))
    if waiting:
        chips.append((i18n.t("daily.window.waiting", count=len(waiting)),
                      i18n.t("daily.window.waiting_tip", names=", ".join(waiting)), "tier_alert"))
    unseen = [row.name for row in daily.rows if row.unseen]
    if unseen and window is daily.next:
        chips.append((i18n.t("daily.window.unseen", count=len(unseen)), ", ".join(unseen), "unseen"))
    return chips


def need_text(row: Row) -> str:
    """한 바퀴에 걸릴 시간 - 근거를 다른 계정에서 빌렸으면 `어림`."""

    if row.unseen or row.full_seconds <= 0:
        return "-"
    text = scan_plan.left_text(row.full_seconds)
    return i18n.t("daily.need.guessed", need=text) if row.guessed else text


def _need_line(row: Row) -> str:
    """한 바퀴의 시간이 어디서 온 값인가 - 지난 바퀴에 실제로 든 시간이면 언제 · 몇 번에 나눠 쟀는지."""

    need = need_text(row)
    if row.unseen or row.borrowed:
        return i18n.t("daily.tip.need_borrowed", need=need)
    if row.period[1] is None:
        return i18n.t("daily.tip.need_so_far", need=need)       # 첫 바퀴를 재는 중 - 지금까지의 빠르기로
    when = scan_overview.span_text(*row.period)
    if row.guessed:
        return i18n.t("daily.tip.need_rough", need=need, when=when)
    if row.stretches > 1:
        when = i18n.t("daily.tip.stretches", when=when, count=row.stretches)
    return i18n.t("daily.tip.need", need=need, when=when)


def size_text(row: Row) -> str:
    """`61.2 TB · 1,830만` - 크기와 센 파일 수 (걸리는 시간은 용량이 아니라 파일 수로 정해진다)."""

    if row.measured_kb is None:
        return "-"
    size = formatting.format_kb(row.measured_kb)
    return size if row.files is None else i18n.t("daily.size", size=size, files=formatting.format_count(row.files))


def when_text(row: Row, window: Optional[WindowPlan]) -> str:
    """다음 밤의 자리 - `갈래 3 · 22:00 → 01:10`. 이미 끝냈거나 못 돌면 `-`."""

    if row.turn is None or window is None:
        return "-"
    return i18n.t("daily.when", lane=row.turn.lane + 1, start=_moment(row.turn.start, window.opens),
                  end=_moment(row.turn.end, window.opens))


def result_chip(row: Row, window: Optional[WindowPlan]) -> Tuple[str, str]:
    """다음 밤에 끝나나 `(글, 알약 종류)`."""

    if row.unseen:
        return i18n.t("daily.result.unseen"), "unseen"
    if row.done_at is not None:
        near = window.opens if window is not None else row.done_at
        return i18n.t("daily.result.already", when=_moment(row.done_at, min(near, row.done_at))), "tier_normal"
    if row.turn is None:
        return i18n.t("daily.result.waiting"), "tier_alert"
    if row.turn.finished:
        return i18n.t("daily.result.done"), "tier_normal"
    after = 1.0 - row.turn.left / row.full_seconds if row.full_seconds > 0 else 0.0
    return i18n.t("daily.result.carry", percent=percent(max(0.0, min(0.99, after)))), "tier_warn"


def weeknight_chip(row: Row) -> Tuple[str, str]:
    """평일 밤만 이어 돌면 몇 밤째에 끝나나 (모두 처음부터)."""

    if row.unseen:
        return "-", "soft"
    number = row.night_number
    if number is None:
        return i18n.t("daily.weeknight.beyond", nights=NIGHTS_AHEAD), "tier_emergency"
    if number == 1:
        return i18n.t("daily.weeknight.one"), "tier_normal"
    return i18n.t("daily.weeknight.many", number=number), "tier_warn" if number <= 3 else "tier_alert"


def turn_tip(turn: night_plan.Turn, window: WindowPlan) -> str:
    end = (i18n.t("daily.tip.ends", when=_moment(turn.end, window.opens)) if turn.finished
           else i18n.t("daily.tip.carries", left=scan_plan.left_text(turn.left)))
    head = i18n.t("daily.tip.backup", name=turn.name) if turn.backup else turn.name
    return "\n".join([head, i18n.t("daily.when", lane=turn.lane + 1, start=_moment(turn.start, window.opens),
                                   end=_moment(turn.end, window.opens)), end])


def row_tip(row: Row, daily: DailyPass) -> str:
    """계정 하나의 툴팁 - 볼륨 · 한 바퀴 · 이번 바퀴에 잰 몫 · 다음 밤 · 휴일 구간."""

    lines = [row.name, i18n.t("daily.tip.volume", volume=row.volume or "?")]
    if row.measured_kb is not None or row.files is not None:
        lines.append(i18n.t("daily.tip.size", size=formatting.format_kb(row.measured_kb),
                            files=formatting.format_count(row.files)))
    lines.append(_need_line(row))
    if row.files and not row.guessed and not row.unseen and row.full_seconds >= 1:
        lines.append(i18n.t("daily.tip.rate", rate=formatting.format_count(int(row.files / row.full_seconds))))
    if 0 < row.fraction < 1:
        lines.append(i18n.t("daily.tip.share", percent=percent(row.fraction)))
    if row.turn is not None and daily.next is not None:
        lines += turn_tip(row.turn, daily.next).split("\n")[1:]
    if daily.holiday is not None and row.holiday is not None:
        lines.append(i18n.t("daily.tip.holiday_done", when=_moment(row.holiday.end, daily.holiday.opens))
                     if row.holiday.finished else i18n.t("daily.tip.holiday_carry"))
    return "\n".join(lines)


def strength_chips(week) -> Tuple[List[Tuple[str, str, str]], str]:
    """지난 이레의 밤 · 주말이 실제로 돈 세기 - `(알약들, 앞 글)`. 기록이 없으면 `([], "")`.

    위의 어림은 건 세기 그대로 돈다고 본 것이다 - 이 비율이 낮으면 그만큼 밀린다 (2026-12-24 "평일 밤 7x16
    인데 너무 안 돌아")."""

    if week is None or week.total <= 0:
        return [], ""
    share = week.full_share
    tip = i18n.t("daily.strength.tip", runs=week.runs, total=_hours(week.total), full=_hours(week.full),
                 lowered=_hours(week.lowered), held=_hours(week.held))
    kind = "tier_normal" if share >= 0.8 else ("tier_warn" if share >= 0.5 else "tier_alert")
    top = f" {week.top}" if week.top else ""
    chips = [(i18n.t("daily.strength.full", top=top, percent=percent(share)), tip, kind)]
    if week.lowered >= 60:
        chips.append((i18n.t("daily.strength.lowered", took=_hours(week.lowered), level=week.longest_lowered()),
                      tip, "tier_normal" if share >= 0.8 else "tier_warn"))
    if week.held >= 60:
        chips.append((i18n.t("daily.strength.held", took=_hours(week.held)), tip, "soft"))
    return chips, i18n.t("daily.strength.lead", total=_hours(week.total))


def _hours(seconds: float) -> str:
    """`45분` / `3시간 20분` / `52시간` - 이틀이 넘어도 시간으로 (`scan_plan.left_text` 는 날로 바꾼다)."""

    if seconds >= 48 * 3600:
        return i18n.t("plan.hours", hours=int(round(seconds / 3600)))
    return scan_plan.left_text(seconds)


def verdict_text(daily: DailyPass) -> str:
    if daily.verdict == VERDICT_SHORT:
        return i18n.t(f"daily.verdict.short_{daily.short_of}", days=_days(daily.pass_days))
    if daily.verdict == VERDICT_NIGHT:
        spare = daily.night_window - daily.night_seconds
        return i18n.t("daily.verdict.night", spare=scan_plan.left_text(spare))
    return i18n.t(f"daily.verdict.{daily.verdict}")


def _days(days: float) -> str:
    if days == float("inf"):
        return "?"
    return f"{days:.1f}".rstrip("0").rstrip(".")


def percent(share: float) -> int:
    return int(round(share * 100))


def backup_text(share: float) -> str:
    """백업이 하루에 도는 몫 `하루에 한 바퀴의 62%` - 두 바퀴가 넘으면 바퀴 수로 (바뀐 폴더만 보는 백업은 하루에 열다섯 바퀴도
    돈다 - '한 바퀴의 1503%' 는 읽히지 않는다)."""

    if share >= 2:
        return i18n.t("daily.backup.passes", count=int(share))
    return i18n.t("daily.backup.text", percent=percent(share))


def code_text(daily: DailyPass) -> str:
    """진단 · 터미널 한 줄 - `하루 한 바퀴: 밤 프로젝트 · 낮 백업으로 됨 (밤 8시간 · 프로젝트 5시간 ·
    백업 하루에 173% · 갈래 6)`."""

    return i18n.t(
        "daily.line", verdict=verdict_text(daily), hours=f"{daily.night_hours:g}",
        project=scan_plan.left_text(daily.project_seconds), backup=percent(daily.backup_share),
        lanes=daily.night_lanes,
    )
