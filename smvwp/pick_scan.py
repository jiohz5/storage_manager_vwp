"""지금 잴 계정을 고르기 - 무엇을, 얼마나 세게, 언제쯤 끝나나 (Qt 없음).

2026-12-24 사용자 "지금 낮 스캔을 수동 실행해도 뭔지 모르겠음 - 타겟을 잡아서 실행하게". '지금 실행' 은 낮 스캔과 같은 줄로
모든 계정을 돌았다: 낮은 백업이 먼저라, 프로젝트를 보려고 눌러도 백업부터 재고 있었다. 이제 고른 계정만 고른 차례로
잰다 (`nightly_scan.run_nightly_scan(only=)`). 고르기 전에 걸릴 시간이 보이게 여기서 어림한다.

어림은 '하루 한 바퀴 되나' 와 같은 재료다 - 계정마다 지난 바퀴를 재는 데 실제로 든 시간
(`scan_overview.AccountCoverage`), 밤에 잰 것을 낮에 재면 스레드가 적은 만큼 느리게 (`daily_pass` 와 같은 비). 줄은
스캔과 같다 (`night_plan`)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence

from . import config as config_module
from . import health, i18n, night_plan, nightly_scan, run_history, scan_overview, scan_window

BLOCK_NO_ROOTS = "no_roots"    # 백업 계정인데 담기는 위치가 없다 - 잴 곳이 없다


@dataclass
class Choice:
    """고를 수 있는 계정 하나."""

    account_id: str
    name: str
    volume: str
    backup: bool = False
    blocked: str = ""                              # 고를 수 없는 까닭 (`BLOCK_*`)
    unseen: bool = False                           # 지난번에 경로를 못 봤다 - 고를 수는 있다
    last_completed_at: Optional[datetime] = None
    fraction: float = 0.0                          # 이번 바퀴에 잰 몫 (하다 만 계정)
    resumes: bool = False                          # 하다 만 자리부터 잇는다
    seconds: float = 0.0                           # 지금 세기로 걸릴 시간 어림
    guessed: bool = False                          # 근거가 없어 다른 계정의 값을 빌린 어림


@dataclass
class Estimate:
    """고른 계정들을 지금 세기로 돌리면."""

    mode: str
    lanes: int
    threads: int
    closes: datetime                # 낮이면 밤 스캔이 여는 때, 밤이면 창이 닫히는 때
    plan: night_plan.Plan

    @property
    def daytime(self) -> bool:
        return self.mode == nightly_scan.MODE_DAY


def slower(settings, now: datetime) -> float:
    """지금 세기가 밤보다 몇 배 느린가 (스레드 비 - `daily_pass` 와 같은 셈)."""

    if nightly_scan.planned_mode(settings, now) != nightly_scan.MODE_DAY:
        return 1.0
    return max(1.0, max(1, int(settings.checkpoint_workers)) / max(1, int(settings.daytime_walk_workers)))


def choices(overview, config, now: Optional[datetime] = None) -> List[Choice]:
    """켜진 계정 모두 - 프로젝트부터, 오래 못 끝낸 것부터 (한 번도 못 끝낸 것이 맨 앞)."""

    now = now or datetime.now()
    accounts = config_module.enabled_accounts(config)
    volumes = nightly_scan.volumes_of(accounts)
    coverage = {item.account_id: item for item in (overview.accounts if overview is not None else ())}
    times = slower(config.settings, now)
    out = []
    for account in accounts:
        item = coverage.get(account.account_id)
        choice = Choice(account.account_id, account.name, volumes.get(account.account_id, ""),
                        backup=health.looks_like_backup(account))
        if nightly_scan.scan_roots(account) == []:
            choice.blocked = BLOCK_NO_ROOTS
        if item is None:
            choice.guessed = True
        else:
            choice.unseen = item.state == scan_overview.UNSEEN
            choice.last_completed_at = item.last_completed_at
            choice.resumes = item.state == scan_overview.DOING
            choice.fraction = item.fraction if choice.resumes else 0.0
            choice.seconds = (item.work_seconds if choice.resumes else item.full_seconds) * (
                1.0 if item.by_day else times)
            choice.guessed = item.guessed
        out.append(choice)
    return sorted(out, key=lambda choice: (choice.backup, choice.last_completed_at or datetime.min, choice.name))


def estimate(picked: Sequence[Choice], settings, now: Optional[datetime] = None) -> Estimate:
    """고른 차례 그대로 갈래에 넣어 본다 - 밤이면 고른 것이 먼저 (나머지는 그 뒤라 여기서 보지 않는다)."""

    now = now or datetime.now()
    mode = nightly_scan.planned_mode(settings, now)
    start, end = settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour
    if mode == nightly_scan.MODE_DAY:
        lanes, per_volume = max(1, int(settings.daytime_parallel_volumes)), 1
        threads = max(1, int(settings.daytime_walk_workers))
        closes = now.replace(hour=start, minute=0, second=0, microsecond=0)
        if closes <= now:                 # pragma: no cover - 낮이면 늘 앞에 있다
            closes += timedelta(days=1)
    else:
        lanes, per_volume = scan_overview.window_lanes(settings, mode == nightly_scan.MODE_WEEKEND)
        threads = max(1, int(settings.checkpoint_workers))
        closes = scan_window.next_window_end(now, end, scan_window.weekend_through(settings), start)
    works = [night_plan.Work(choice.account_id, choice.name, choice.seconds, choice.backup, choice.resumes)
             for choice in picked]
    volumes: Dict[str, str] = {choice.account_id: choice.volume for choice in picked}
    plan = night_plan.fill(now, closes, works, volumes, lanes, per_volume, (),
                           {choice.account_id for choice in picked})
    return Estimate(mode, lanes, threads, closes, plan)


def strength_text(result: Estimate) -> str:
    """`낮 세기 - 갈래 2 × 8스레드`."""

    return i18n.t(f"pick.strength.{result.mode}", lanes=result.lanes, threads=result.threads)


def mode_text(result: Estimate) -> str:
    """지금 돌리면 어떻게 되나 - 낮이면 약하게 · 밤에 넘김, 밤이면 나머지도 이어서."""

    closes = run_history.clock(result.closes, result.plan.opens)
    return i18n.t("pick.note.day" if result.daytime else "pick.note.night", closes=closes)


def summary_text(picked: Sequence[Choice], result: Estimate) -> str:
    """`고른 계정 3개 · 어림 4시간 10분 · 14:30쯤 모두 끝` / 창이 먼저 닫히면 무엇이 어디까지."""

    if not picked:
        return i18n.t("pick.summary.none")
    plan, now = result.plan, result.plan.opens
    head = i18n.t("pick.summary.count", count=len(picked))
    if any(choice.seconds <= 0 for choice in picked):
        return i18n.t("pick.summary.unknown", head=head)      # 아직 상태를 못 읽었다 - 1분이라 지어내지 않는다
    if plan.complete:
        last = max(turn.end for turn in plan.turns)
        return i18n.t("pick.summary.done", head=head, length=run_history.length_text((last - now).total_seconds()),
                      at=run_history.clock(last, now))
    closes = run_history.clock(result.closes, now)
    finished = [turn.name for turn in plan.turns if turn.finished]
    rest = [turn.name for turn in plan.turns if not turn.finished] + [work.name for work in plan.waiting]
    return i18n.t("pick.summary.part", head=head, closes=closes, done=len(finished),
                  rest=run_history.names_text(rest))


def oldest(options: Sequence[Choice], count: int = 3) -> List[str]:
    """오래 못 끝낸 프로젝트 `count` 개 (고를 수 있는 것만)."""

    return [choice.account_id for choice in options if not choice.blocked and not choice.backup][:count]


def unfinished(options: Sequence[Choice]) -> List[str]:
    """하다 만 계정들."""

    return [choice.account_id for choice in options if not choice.blocked and choice.resumes]


def finished_text(summary) -> str:
    """손으로 연 실행이 끝났을 때의 한 줄 - `고른 스캔 끝 - 2개 끝냄 · 1개 이어서`."""

    done = sum(1 for item in summary.accounts if item.baseline_status == nightly_scan.DRAIN_DONE)
    carried = sum(1 for item in summary.accounts if item.baseline_status == nightly_scan.DRAIN_INTERRUPTED)
    failed = sum(1 for item in summary.accounts
                 if item.baseline_status in (nightly_scan.DRAIN_FAILED, nightly_scan.BASELINE_UNAVAILABLE))
    parts = [i18n.t("live.done", count=done)]
    if carried:
        parts.append(i18n.t("pick.finished.carry", count=carried))
    if failed:
        parts.append(i18n.t("live.failed", count=failed))
    return i18n.t("pick.finished", parts=" · ".join(parts))
