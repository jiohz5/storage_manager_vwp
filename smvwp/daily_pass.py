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
- 계정 하나의 한 바퀴 = 디렉터리 수 x 디렉터리 하나에 든 시간(중앙값) -
  `scan_overview.AccountCoverage.full_seconds`. 근거가 없으면 다른 계정의 중앙값을 빌린다
  (`guessed`). 빠르기는 실제로 돈 밤의 것이라, 한 볼륨에서 둘이 같이 돌아 서로 느려졌으면
  다음 날 어림이 그만큼 늘어난다 - 저절로 맞아진다.
- 밤은 야간 스캔과 **같은 짜임**으로 센다 (`nightly_scan.shift_phases` · `_plan_groups`): 프로젝트 몫
  다음에 백업 몫, 몫마다 갈래(볼륨 묶음)가 함께 돌고 갈래 안 계정은 하나씩. 몫 시간 = 가장 긴 갈래.
- **프로젝트**: 밤 시간 / 프로젝트 몫 - 1 이 넘으면 밤마다 프로젝트 한 바퀴.
- **백업**: 프로젝트가 끝나고 남은 밤 / 밤의 백업 몫 + 낮 시간 / 낮의 백업 몫. 낮은 백업만 센다
  (낮 스캔은 백업 몫이 먼저 - `nightly_scan.off_shift`), 볼륨마다 하나, `daytime_parallel_volumes`
  갈래, 스레드가 밤보다 적은 만큼 느리게 (`daytime_walk_workers / checkpoint_workers`) - 낮은 부하
  안전장치가 쉬게도 하니 넉넉히 잡지 않는다. 1 이 넘으면 하루에 백업 한 바퀴.
- 스레드는 16 까지만 권한다 (`USEFUL_THREADS`) - 그 위는 빨라지지 않고 서버 CPU 만 더 쓴다.

2026-12-18 사용자 "백업 계정 스캐닝은 평일 주간에 새로 생긴 dir 기준으로만" · "평일 밤이건 주말이건
프로젝트 계정들 위주로". 낮 스캔을 켜 두면 백업은 **평일 낮만** 센다 - 남은 밤은 백업에 쓰지 않는다
(`nightly_scan.night_projects_only`). 백업 계정은 계정 설정의 담기는 위치 아래만 재므로
(`nightly_scan.scan_roots`), 위치가 없어 재지 않는 백업 계정은 세지 않는다. 낮 스캔이 꺼져 있으면 예전처럼
프로젝트 뒤 남은 밤에.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import config as config_module
from . import health, i18n, nightly_scan, scan_overview, scan_plan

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


@dataclass
class Lane:
    """몫에서 가장 긴 갈래 - 그 안 계정은 하나씩 돈다."""

    seconds: float
    names: List[str]
    biggest: str               # 그 갈래에서 가장 오래 걸리는 계정
    biggest_seconds: float
    shared_volume: bool        # 한 볼륨의 계정 둘 이상이 이 갈래에서 줄 서 있다
    many_volumes: bool         # 다른 볼륨들이 상한에 막혀 이 갈래에 이어 붙었다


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
    night_seconds: float = 0.0     # 밤 짜임으로 프로젝트 몫 + 백업 몫
    phase_seconds: List[Tuple[str, float]] = field(default_factory=list)   # (몫, 초)
    day_hours: float = 0.0         # 0 이면 낮 스캔 안 함
    day_lanes: int = 1
    day_seconds: float = 0.0       # 낮 짜임으로 백업 몫 (낮은 백업을 맡는다)
    day_slower: float = 1.0        # 낮이 밤보다 몇 배 느린가 (스레드 비)
    backup_at_night: bool = True   # 밤에 백업도 도나 - 낮 스캔이 꺼져 있을 때만 (켜 두면 백업은 평일 낮만)
    longest: Optional[Lane] = None         # 프로젝트 몫에서 가장 긴 갈래 (프로젝트가 없으면 None)
    backup_longest: Optional[Lane] = None  # 밤 백업 몫에서 가장 긴 갈래
    levers: List[Tuple[str, str, str]] = field(default_factory=list)   # (열쇠, 글, 툴팁)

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
        """프로젝트 몫이 끝나고 남은 밤."""

        return max(0.0, self.night_window - self.project_seconds)

    @property
    def backup_night_share(self) -> float:
        if self.backup_seconds <= 0 or not self.backup_at_night:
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
        if self.night_share >= 1 and (self.backup_at_night or self.backup_seconds <= 0):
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


def _phases(accounts, seconds: Dict[str, float], later, parallel: int, per_volume: int,
            slower: float = 1.0):
    """`[(몫, 초, 가장 긴 갈래 (초, 계정들))]` 과 함께 도는 갈래 수 - 야간 스캔과 같은 짜임."""

    later_ids = {account.account_id for account in accounts if later(account)}
    phases, lanes = [], 1
    for phase in nightly_scan.shift_phases(accounts, later_ids):
        groups, together, count = nightly_scan._plan_groups(phase, parallel, per_volume)
        spans = [(sum(seconds[account.account_id] for account in group) * slower, group)
                 for group in groups]
        lanes = max(lanes, count)
        if together:
            longest = max(spans, key=lambda span: span[0])
            phase_seconds = longest[0]
        else:
            # 함께 돌지 않으면 갈래들이 하나씩 - 다 더한다.
            phase_seconds = sum(span[0] for span in spans)
            longest = (phase_seconds, [account for _seconds, members in spans for account in members])
        # 몫은 백업이냐 아니냐로 갈렸다 (`nightly_scan.off_shift`).
        share = SHARE_BACKUP if health.looks_like_backup(phase[0]) else SHARE_PROJECT
        phases.append((share, phase_seconds, longest))
    return phases, lanes


def _lane(span, seconds: Dict[str, float]) -> Lane:
    lane_seconds, group = span
    biggest = max(group, key=lambda account: seconds[account.account_id])
    volumes = nightly_scan.group_accounts_by_volume(list(group))
    return Lane(
        seconds=lane_seconds,
        names=[account.name for account in group],
        biggest=biggest.name,
        biggest_seconds=seconds[biggest.account_id],
        shared_volume=any(len(volume) > 1 for volume in volumes),
        many_volumes=len(volumes) > 1,
    )


def build(overview: scan_overview.Overview, config, cron=None) -> DailyPass:
    settings = config.settings
    items = {item.account_id: item for item in overview.accounts
             if item.state != scan_overview.UNSEEN}
    # 담기는 위치가 없는 백업 계정은 재지 않는다 (`nightly_scan.scan_roots`) - 셀 것도 없다.
    accounts = [account for account in config_module.enabled_accounts(config)
                if account.account_id in items and nightly_scan.scan_roots(account) != []]
    result = DailyPass()
    if not accounts:
        return result
    seconds = {account.account_id: max(60.0, items[account.account_id].full_seconds)
               for account in accounts}
    start_hour, end_hour = scan_plan.window_hours(settings)
    parallel = max(1, int(getattr(settings, "nightly_parallel_accounts", 1)))
    per_volume = nightly_scan.night_per_volume(settings, False, False)
    threads = max(1, int(getattr(settings, "checkpoint_workers", 1)))
    day_threads = max(1, int(getattr(settings, "daytime_walk_workers", 1)))
    backups = [account for account in accounts if health.looks_like_backup(account)]

    result.accounts = len(accounts)
    result.backups = len(backups)
    result.projects = len(accounts) - len(backups)
    result.guessed = sum(1 for account in accounts if items[account.account_id].guessed)
    result.work_seconds = sum(seconds.values())
    result.night_hours = float((end_hour - start_hour) % 24 or 24)
    result.per_volume = per_volume
    result.volumes = len(nightly_scan.group_accounts_by_volume(accounts))

    result.backup_at_night = not nightly_scan.night_projects_only(False, settings)
    phases, lanes = _phases(accounts, seconds, nightly_scan.off_shift(False), parallel, per_volume)
    result.phase_seconds = [(share, phase_seconds) for share, phase_seconds, _longest in phases]
    # 밤이 맡는 몫만 - 낮 스캔을 켜 두면 백업은 밤에 돌지 않는다.
    result.night_seconds = sum(phase_seconds for share, phase_seconds, _longest in phases
                               if share == SHARE_PROJECT or result.backup_at_night)
    result.night_lanes = lanes
    for share, _phase_seconds, longest in phases:
        if share == SHARE_PROJECT:
            result.longest = _lane(longest, seconds)
        else:
            result.backup_longest = _lane(longest, seconds)

    result.day_hours = _day_hours(settings, cron)
    if result.day_hours and backups:
        # 낮은 백업을 맡는다 - 볼륨마다 하나, 스레드가 적은 만큼 느리게.
        result.day_slower = max(1.0, threads / day_threads)
        day, day_lanes = _phases(backups, seconds, lambda _account: False,
                                 max(1, int(getattr(settings, "daytime_parallel_volumes", 1))), 1,
                                 result.day_slower)
        result.day_seconds = sum(phase_seconds for _share, phase_seconds, _longest in day)
        result.day_lanes = day_lanes
    result.levers = _levers(result, accounts, backups, settings, parallel, threads, day_threads)
    return result


def _levers(result: DailyPass, accounts, backups, settings, parallel: int, threads: int,
            day_threads: int):
    """모자란 몫에 무엇을 올리나 - 그 몫의 가장 긴 갈래를 줄이는 것만, 효과 큰 차례로."""

    if result.short_of == SHARE_PROJECT:
        return _project_levers(result, accounts, parallel, threads)
    if result.short_of == SHARE_BACKUP:
        return _backup_levers(result, backups, settings, day_threads)
    return []


def _project_levers(result: DailyPass, accounts, parallel: int, threads: int):
    lane = result.longest
    if lane is None:
        return []
    levers = []
    room = nightly_scan.lane_room(accounts, result.per_volume)
    if lane.many_volumes and parallel < min(room, MAX_PARALLEL):
        wanted = min(room, MAX_PARALLEL)
        levers.append(("parallel", i18n.t("daily.lever.parallel", old=parallel, new=wanted),
                       i18n.t("daily.lever.parallel_tip", lanes=wanted)))
    if lane.shared_volume and result.per_volume < MAX_SAME_VOLUME:
        levers.append(("same_volume",
                       i18n.t("daily.lever.same_volume", old=result.per_volume, new=result.per_volume + 1),
                       i18n.t("daily.lever.same_volume_tip")))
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


def code_text(daily: DailyPass) -> str:
    """진단 · 터미널 한 줄 - `하루 한 바퀴: 밤 프로젝트 · 낮 백업으로 됨 (밤 8시간 · 프로젝트 5시간 ·
    백업 하루에 173% · 갈래 6)`."""

    return i18n.t(
        "daily.line", verdict=verdict_text(daily), hours=f"{daily.night_hours:g}",
        project=scan_plan.left_text(daily.project_seconds), backup=percent(daily.backup_share),
        lanes=daily.night_lanes,
    )
