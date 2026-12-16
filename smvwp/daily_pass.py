"""하루 한 바퀴 되나 - 등록한 계정을 평일 하루(밤 + 낮)에 다 잴 수 있나, 안 되면 무엇을 더.

2026-12-16 사용자 "지금 내가 등록한 걸 꼭 하루 한 바퀴 돌릴 수 있는지 안 되는지, 그럼 자원을
더 투입해야 하는지 볼 것". 상세 스캔 현황 맨 위 카드가 이것을 그린다.

## 어림
- 계정 하나의 한 바퀴 = 디렉터리 수 x 디렉터리 하나에 든 시간(중앙값) -
  `scan_overview.AccountCoverage.full_seconds`. 근거가 없으면 다른 계정의 중앙값을 빌린다
  (`guessed`). 빠르기는 실제로 돈 밤의 것이라, 한 볼륨에서 둘이 같이 돌아 서로 느려졌으면
  다음 날 어림이 그만큼 늘어난다 - 저절로 맞아진다.
- 밤은 야간 스캔과 **같은 짜임**으로 센다 (`nightly_scan.shift_phases` · `_plan_groups`): 프로젝트 몫
  다음에 백업 몫, 몫마다 갈래(볼륨 묶음)가 함께 돌고 갈래 안 계정은 하나씩. 밤 한 바퀴 =
  몫마다 가장 긴 갈래의 합.
- 낮은 볼륨마다 하나, `daytime_parallel_volumes` 갈래, 백업 몫 먼저. 스레드가 밤보다 적은
  만큼 느리게 센다 (`daytime_walk_workers / checkpoint_workers`) - 낮은 부하 안전장치가 쉬게도
  하니 넉넉히 잡지 않는다.
- 하루에 한 바퀴의 몇 % = 밤 시간 / 밤 한 바퀴 + 낮 시간 / 낮 한 바퀴. 100% 를 넘으면 하루에 된다.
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
MAX_THREADS = 32
MAX_PARALLEL = 16


@dataclass
class Lane:
    """가장 긴 갈래 - 그 안 계정은 하나씩 돈다."""

    seconds: float
    names: List[str]
    biggest: str               # 그 갈래에서 가장 오래 걸리는 계정
    biggest_seconds: float
    shared_volume: bool        # 한 볼륨의 계정 둘 이상이 이 갈래에서 줄 서 있다
    many_volumes: bool         # 다른 볼륨들이 상한에 막혀 이 갈래에 이어 붙었다


@dataclass
class DailyPass:
    accounts: int = 0
    guessed: int = 0
    work_seconds: float = 0.0      # 계정 다 합친 일 (하나씩 돌면)
    night_hours: float = 0.0
    night_lanes: int = 1
    per_volume: int = 1
    volumes: int = 0
    night_seconds: float = 0.0     # 밤 짜임으로 한 바퀴
    phase_seconds: List[Tuple[str, float]] = field(default_factory=list)   # (몫, 초)
    day_hours: float = 0.0         # 0 이면 낮 스캔 안 함
    day_lanes: int = 1
    day_seconds: float = 0.0
    day_slower: float = 1.0        # 낮이 밤보다 몇 배 느린가 (스레드 비)
    longest: Optional[Lane] = None
    levers: List[Tuple[str, str, str]] = field(default_factory=list)   # (열쇠, 글, 툴팁)

    @property
    def night_share(self) -> float:
        if self.night_seconds <= 0:
            return 1.0
        return self.night_hours * 3600 / self.night_seconds

    @property
    def day_share(self) -> float:
        if self.day_hours <= 0 or self.day_seconds <= 0:
            return 0.0
        return self.day_hours * 3600 / self.day_seconds

    @property
    def share(self) -> float:
        """하루에 한 바퀴의 몇 배 (1 이면 꼭 한 바퀴)."""

        return self.night_share + self.day_share

    @property
    def verdict(self) -> str:
        if not self.accounts:
            return VERDICT_NONE
        if self.night_share >= 1:
            return VERDICT_NIGHT
        if self.share >= 1:
            return VERDICT_DAY
        return VERDICT_SHORT

    @property
    def pass_days(self) -> float:
        """한 바퀴에 평일 며칠."""

        return 1 / self.share if self.share > 0 else float("inf")


def _day_hours(settings, cron) -> float:
    """평일 낮 스캔 시간 - 첫 낮 실행부터 밤이 열릴 때까지. 안 하면 0."""

    first = scan_plan.day_first(cron, settings)
    if first is None:
        return 0.0
    start_hour, end_hour = scan_plan.window_hours(settings)
    opens = max(first[0] + first[1] / 60, float(end_hour))
    return max(0.0, (start_hour - opens) % 24)


def _shift(accounts, seconds: Dict[str, float], later, parallel: int, per_volume: int,
           slower: float = 1.0):
    """`(한 바퀴 초, [(몫, 초)], 가장 긴 갈래, 함께 도는 갈래 수)` - 야간 스캔과 같은 짜임."""

    later_ids = {account.account_id for account in accounts if later(account)}
    total, phases, longest, lanes = 0.0, [], None, 1
    for phase in nightly_scan.shift_phases(accounts, later_ids):
        groups, together, count = nightly_scan._plan_groups(phase, parallel, per_volume)
        spans = [(sum(seconds[account.account_id] for account in group) * slower, group)
                 for group in groups]
        lanes = max(lanes, count)
        if together:
            phase_seconds, group = max(spans, key=lambda span: span[0])
        else:
            # 함께 돌지 않으면 갈래들이 하나씩 - 다 더한다.
            phase_seconds = sum(span[0] for span in spans)
            group = [account for _seconds, members in spans for account in members]
        # 몫은 백업이냐 아니냐로 갈렸다 (`nightly_scan.off_shift`).
        phases.append(("backup" if health.looks_like_backup(phase[0]) else "project", phase_seconds))
        total += phase_seconds
        if longest is None or phase_seconds > longest[0]:
            longest = (phase_seconds, group)
    return total, phases, longest, lanes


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
    accounts = [account for account in config_module.enabled_accounts(config)
                if account.account_id in items]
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

    result.accounts = len(accounts)
    result.guessed = sum(1 for account in accounts if items[account.account_id].guessed)
    result.work_seconds = sum(seconds.values())
    result.night_hours = float((end_hour - start_hour) % 24 or 24)
    result.per_volume = per_volume
    result.volumes = len(nightly_scan.group_accounts_by_volume(accounts))

    night, phases, longest, lanes = _shift(
        accounts, seconds, nightly_scan.off_shift(False), parallel, per_volume)
    result.night_seconds, result.phase_seconds, result.night_lanes = night, phases, lanes
    result.longest = _lane(longest, seconds)

    result.day_hours = _day_hours(settings, cron)
    if result.day_hours:
        result.day_slower = max(1.0, threads / day_threads)
        day, _phases, _longest, day_lanes = _shift(
            accounts, seconds, nightly_scan.off_shift(True),
            max(1, int(getattr(settings, "daytime_parallel_volumes", 1))), 1, result.day_slower)
        result.day_seconds, result.day_lanes = day, day_lanes
    result.levers = _levers(result, accounts, settings, parallel, threads)
    return result


def _levers(result: DailyPass, accounts, settings, parallel: int, threads: int):
    """밤만으로 모자라면 무엇을 올리나 - 가장 긴 갈래를 줄이는 것만, 효과 큰 차례로."""

    if result.night_share >= 1 or result.longest is None:
        return []
    lane = result.longest
    hours = result.night_hours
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
    if threads < MAX_THREADS:
        levers.append(("threads", i18n.t("daily.lever.threads", old=threads, new=min(MAX_THREADS, threads * 2)),
                       i18n.t("daily.lever.threads_tip", name=lane.biggest,
                              need=scan_plan.left_text(lane.biggest_seconds), hours=f"{hours:g}")))
    if not result.day_hours:
        levers.append(("day", i18n.t("daily.lever.day"), i18n.t("daily.lever.day_tip")))
    if result.share < 1 and not any(key in ("parallel", "same_volume", "threads") for key, _t, _p in levers):
        levers.append(("resource", i18n.t("daily.lever.resource"),
                       i18n.t("daily.lever.resource_tip", names=", ".join(lane.names[:4]))))
    return levers


# -- 글 ----------------------------------------------------------------------

def verdict_text(daily: DailyPass) -> str:
    if daily.verdict == VERDICT_SHORT:
        return i18n.t("daily.verdict.short", days=_days(daily.pass_days))
    if daily.verdict == VERDICT_NIGHT:
        spare = daily.night_hours * 3600 - daily.night_seconds
        return i18n.t("daily.verdict.night", spare=scan_plan.left_text(spare))
    return i18n.t(f"daily.verdict.{daily.verdict}")


def _days(days: float) -> str:
    if days == float("inf"):
        return "?"
    return f"{days:.1f}".rstrip("0").rstrip(".")


def code_text(daily: DailyPass) -> str:
    """진단 · 터미널 한 줄 - `하루 한 바퀴: 밤만으로 됨 (밤 8시간에 한 바퀴 5시간 · 갈래 6)`."""

    return i18n.t(
        "daily.line", verdict=verdict_text(daily), hours=f"{daily.night_hours:g}",
        need=scan_plan.left_text(daily.night_seconds), lanes=daily.night_lanes,
        percent=int(round(daily.share * 100)),
    )
