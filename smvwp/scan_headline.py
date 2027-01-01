"""상세 스캔 맨 위의 '지금 상태' - 읽은 현황(`scan_status.StatusSnapshot`)에서 무슨 말을 할지 고른다.

화면(`gui/status_card.py`)은 여기서 낸 것을 놓기만 한다. 전에는 이 판단이 탭의 메서드 하나(130줄)에 그리기와
섞여 있어, 말 하나를 고치려면 창을 띄워야 했다 (2027-01).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, NamedTuple, Optional, Tuple

from . import formatting, i18n, run_history

KIND_KEYS = {
    "cron": "scan.kind.cron",
    "daytime": "scan.kind.daytime",
    "gui": "scan.kind.gui",
    "terminal": "scan.kind.terminal",
}


class Fact(NamedTuple):
    """머리 밑의 알약 하나 - 짧은 글, 그 뜻을 다 적은 툴팁."""

    text: str
    tip: str = ""


@dataclass(frozen=True)
class Headline:
    running: bool = False
    kind: str = ""                  # 도는 스캔의 종류 (`scan_runs.triggered_by`)
    text: str = ""                  # 머리 한 줄
    percent: Optional[int] = None   # 시간으로 낸 진행률 - 모르면 None (막대가 출렁인다)
    done: int = 0
    total: int = 0
    facts: Tuple[Fact, ...] = ()
    path: str = ""                  # 지금 훑는 곳
    current: str = ""               # 그 한 줄 ('지금: 계정 · 경로')


def kind_text(triggered_by: str) -> str:
    """`scan_runs.triggered_by` -> '밤 스캔' · '낮 스캔' · '창에서 연 스캔' · '터미널에서 연 스캔'."""

    return i18n.t(KIND_KEYS.get(str(triggered_by or ""), "scan.kind.other"))


def status_text(status) -> str:
    """실행 상태(`scan_runs.status`)를 사람 말로. 모르는 값은 그대로 보여 준다.

    머리("대기 중 · 지난 실행: …")와 요약 카드가 같이 쓴다."""

    if not status:
        return i18n.t("common.none")
    key = f"digest.status.{status}"
    text = i18n.t(key)
    return status if text == key else text


def running_kind(latest, mine: bool = False, story=None) -> str:
    """도는 스캔의 종류. 도는 실행의 이야기(`story` - 잠금을 쥔 실행을 바로 읽은 것)가 있으면 그것, 없으면 마지막
    실행 행이 '도는 중' 일 때 그 행의 것 (결과 파일은 30초마다라 막 시작한 실행이 아직 없다). 그것도 없으면
    모른다(빈 글). 이 창이 띄운 것이면 'gui'."""

    if mine:
        return "gui"
    if story is not None and story.triggered_by:
        return story.triggered_by
    if latest and str(latest.get("status") or "") == "running":
        return str(latest.get("triggered_by") or "")
    return ""


def new_run_count(snapshot, account_id: str) -> int:
    """지난 스캔 뒤 그 계정에 새로 생긴 과제 run 폴더 수 (옆 메뉴 'run 폴더' 의 '새 N').

    전에는 모든 계정을 더해, '새 7' 을 보고 열면 고른 계정의 둘만 있었다 (2027-01-02)."""

    if snapshot is None:
        return 0
    return sum(int((getattr(entry, "runs", None) or {}).get("new") or 0)
               for entry in (getattr(snapshot, "accounts", None) or ()) if entry.account_id == account_id)


def _field(row, name: str):
    """실행 행의 칸 - 옛 판이 쓴 행에는 없을 수 있다."""

    try:
        return row[name] if row else None
    except (KeyError, IndexError):
        return None


def _story(snapshot, running: bool):
    """도는 실행의 이야기 - 낮 · 손으로 연 것이면 그것, 아니면 도는 밤."""

    if not running:
        return None, None
    live = getattr(snapshot, "live", None)
    night = getattr(snapshot, "night", None)
    return live, live or (night if night is not None and night.running else None)


def _progress(snapshot, live, story) -> Tuple[int, int, Optional[int]]:
    """`(잰 폴더, 모두, 시간으로 몇 %)`. 낮 · 손으로 연 스캔이면 그것이 맡은 계정들만 (계정 둘을 골라 돌려도 모든
    계정의 진행이 보였다). 폴더 수로는 작은 폴더 수백 개를 먼저 재고 90% 라 한다 - 시간을 모를 때만 (판을 바꾼 직후)."""

    if live is not None:
        done, total = run_history.live_totals(live, snapshot.accounts)
    else:
        done = sum(item.baseline_done for item in snapshot.accounts)
        total = sum(item.baseline_total for item in snapshot.accounts)
    share = run_history.time_share(snapshot.accounts, story)
    if share is None and total:
        share = min(1.0, done / total)
    return done, total, int(share * 100) if share is not None else None


def _text(snapshot, kind: str, running: bool, live, percent: Optional[int]) -> str:
    latest = snapshot.latest_run
    if running:
        name = run_history.run_kind(live) if live is not None else kind_text(kind)
        if percent is None:
            return i18n.t("scan.headline.running", kind=name)
        return i18n.t("scan.headline.running_pct", kind=name, percent=percent)
    if not latest:
        return i18n.t("scan.headline.never")
    # 상태 이름('중지됨') 대신 왜 끝났는지 - '밤 시간 끝' · '모두 끝냄' · '2개 못 끝냄' (`run_history`).
    last = next(iter(getattr(snapshot, "history", None) or ()), None)
    ended = (run_history.ending(last).chip if last is not None and last.run_id == latest.get("run_id")
             else status_text(latest["status"]))
    return i18n.t("scan.headline.idle", status=ended)


def facts(snapshot, done: int, total: int, percent: Optional[int]) -> List[Fact]:
    """머리 밑의 알약들 - 폴더 몇 개, 남은 작업, 언제 시작했나, 장비를 얼마나 썼나.

    전에는 '시작 2027-01-04 22:00 · 야간 시간창 아님 (…) · 직전 스캔 CPU: 평균 640% · 최대 1150% (top 기준,
    코어 1개=100%) · …' 한 줄이었다. 알약에는 눈으로 볼 만큼만, 나머지는 툴팁에."""

    latest = snapshot.latest_run
    found: List[Fact] = []
    if total:
        # 분모(total)는 도중에 늘 수 있다 (시간 초과로 폴더를 쪼개면) - 툴팁에 적어 두면 숫자를 지어내는 것이 아니다.
        found.append(Fact(i18n.t("scan.progress_counts", done=done, total=total,
                                 percent="-" if percent is None else f"{percent}%"),
                          i18n.t("scan.progress_tip")))
    pending = sum(item.pending_baseline_count for item in snapshot.accounts)
    if pending:   # 멈춰 있어도 - 아침에 멈춘 밤은 다음 밤에 이어서 돈다
        found.append(Fact(i18n.t("scan.pending_tasks", count=pending)))
    if latest:
        found.append(Fact(i18n.t("scan.latest_started", started_at=formatting.local_minute_text(latest["started_at"])),
                          snapshot.window_description or ""))
    found += usage_facts(latest)
    return found


def usage_facts(latest) -> List[Fact]:
    """직전(도는 중이면 지금) 스캔이 이 장비를 얼마나 썼나 - 상세 스캔이 얼마나 무거운지는 미리 알 수 없어, 실제로
    돈 결과로 말한다. `top` 을 띄워 놓고 대조할 수 있게 그 셈(코어 1개 = 100%)은 툴팁에."""

    average, peak = _field(latest, "cpu_top_percent_avg"), _field(latest, "cpu_top_percent_peak")
    system = _field(latest, "cpu_system_percent_avg")
    if average is None or peak is None:
        return []
    found = [Fact(
        i18n.t("scan.fact.cpu", system=f"{system:.0f}") if system is not None
        else i18n.t("scan.fact.cpu_top", avg=f"{average:.0f}"),
        i18n.t("scan.cpu_usage", avg=f"{average:.0f}", peak=f"{peak:.0f}",
               system=f"{system:.1f}" if system is not None else "-"))]
    # 메모리는 최고치만 - '스캔이 메모리를 위협했나' 에 답하는 것은 평균이 아니라 순간 최대다.
    memory, share = _field(latest, "rss_peak_kb"), _field(latest, "memory_peak_percent")
    if memory:
        size = formatting.format_kb(memory)
        found.append(Fact(
            i18n.t("scan.fact.memory", peak=size),
            i18n.t("scan.memory_usage", peak=size, percent=f"{share:.1f}" if share is not None else "-")))
    return found


def _current(latest, names: Dict[str, str]) -> Tuple[str, str]:
    """`(지금 훑는 경로, 그 한 줄)` - 폴더 하나가 몇 분씩 걸릴 수 있어 '실행 중' 만으로는 멈춘 것과 구분되지 않는다."""

    path = _field(latest, "current_path") or ""
    if not path:
        return "", ""
    account = names.get(_field(latest, "current_account_id") or "", i18n.t("common.none"))
    return path, i18n.t("scan.current_target", account=account, path=path)


def of(snapshot, mine: bool, names: Dict[str, str]) -> Headline:
    """`mine` - 이 창이 띄운 스캔이 도는 중인가. `names` 는 계정 id -> 이름."""

    running = bool(snapshot.is_running or mine)
    live, story = _story(snapshot, running)
    done, total, percent = _progress(snapshot, live, story)
    kind = running_kind(snapshot.latest_run, mine, story) if running else ""
    path, current = _current(snapshot.latest_run, names) if running else ("", "")
    return Headline(
        running=running, kind=kind, text=_text(snapshot, kind, running, live, percent), percent=percent,
        done=done, total=total, facts=tuple(facts(snapshot, done, total, percent)), path=path, current=current)
