"""끝을 못 내고 사라진 밤 스캔을 다시 띄운다 (Qt 없음) - 15분 수집이 제 일을 마친 뒤 부른다, 2026-12-26.

밤 스캔은 22시에 한 번만 뜬다. 그 실행이 죽거나(메모리가 모자라 커널이 죽임 · 세그폴트 · 장비 재시작) 22시에 뜨지
못하면, 시간창이 몇 시간 남았든 다음 22시까지 아무것도 돌지 않았다 - 금요일 밤이면 토요일 밤까지 하루다. 낮 스캔은
매시 떠서 스스로 잇는다.

이제 수집이 한 번 본다: 시간창이 열려 있고, 아무도 재고 있지 않고, 이 시간창의 실행이 끝을 못 냈으면 **이 계정
crontab 의 밤 줄** 을 cron 이 띄우듯 다시 띄운다. 끝낸 계정은 건너뛰고 재던 자리부터 잇는다 (스캔이 늘 하는 일).

다시 띄우지 않는 때: 다 끝냈다 · 사람이 안전 중지를 눌렀다 · 밤 줄이 없거나 꺼 두었다 · setup_cron 이 일하는 중이다 ·
부하 시험이 도는 중이다 · 시간창이 30분도 안 남았다. 한 시간창에 여섯 번까지, 갈수록 뜸하게 - 뜨자마자 또 죽는 것을
밤새 되풀이하지 않는다."""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from . import atomic, cron_setup, loadtest_mark, scan_lock, scan_store, scan_window
from .scan_store import runs

logger = logging.getLogger(__name__)

# 22시 줄이 뜨고도 잠금을 기다릴 수 있다 (`nightly_scan.DEFAULT_LOCK_WAIT_SECONDS` 20분) - 그 뒤에도 실행이 없으면 못
# 뜬 것이다.
LATE = timedelta(minutes=30)
# 이보다 적게 남았으면 다시 띄우지 않는다.
ENOUGH = timedelta(minutes=30)
# 밤 줄이 이 안에 뜬다 (주말 구간의 토 · 일 22시) - cron 에 맡긴다.
SOON = timedelta(minutes=20)
# setup_cron 이 멈춘 것은 setup_cron 이 다시 띄운다 - 이만큼 지나도 아무것도 안 떴을 때만 나선다.
SETUP_CRON_TURN = timedelta(minutes=20)
# 앞서 다시 띄운 뒤 쉬는 분들 (처음은 곧바로). 수집은 15분마다 몇 초씩 어긋나 떠서 조금 짧게 둔다.
WAIT_MINUTES = (0, 13, 28, 58, 118, 238)

NOT_STARTED, DIED, FAILED, CUT = "not_started", "died", "failed", "cut"
WHY_TEXT = {NOT_STARTED: "이 시간창에 뜬 밤 스캔이 없음", DIED: "끝을 적지 못하고 끊김", FAILED: "오류로 끝남",
            CUT: "다 못 돌고 끝남"}

_LINE = re.compile(r"^\s*(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.*)$")


@dataclass
class Attempts:
    """이 시간창에 다시 띄운 때들 (`<data>/view/revive.json`)."""

    opened: str = ""
    at: List[str] = field(default_factory=list)


def state_path(data_dir) -> Path:
    return Path(data_dir) / "view" / "revive.json"


def read_attempts(data_dir, opened: datetime) -> Attempts:
    """이 시간창의 것만 - 없거나 깨졌거나 지난 창의 것이면 빈 것."""

    key = opened.isoformat(timespec="minutes")
    try:
        raw = json.loads(state_path(data_dir).read_text(encoding="utf-8"))
        if raw["opened"] == key:
            return Attempts(key, [str(datetime.fromisoformat(item)) for item in raw["at"]])
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return Attempts(key)


def why_over(rows: Sequence, now: datetime) -> str:
    """이 시간창의 실행들(새것부터)을 보고 - 끝을 못 냈으면 까닭 (`WHY_TEXT`), 다시 띄울 일이 아니면 "". 아무도 재고
    있지 않을 때 (잠금이 비었을 때) 부른다."""

    for row in rows:
        if row["picked"]:
            continue                         # 사람이 고른 계정만 잰 실행 - 밤 스캔은 따로 본다
        code, _sep, detail = (row["end_note"] or "").partition("|")
        if row["ended_at"] is None and row["status"] == "running":
            return DIED                      # 잠금이 비었는데 '도는 중' 이다
        if row["status"] == "completed" or code == runs.END_LOCK_LOST:
            return ""
        if code == runs.END_STOP or row["status"] == "stopped":
            by = detail.partition(" ")[0]
            if by == runs.STOP_SETUP_CRON:
                ended = scan_window.local_time_of(row["ended_at"])
                return CUT if ended is not None and now - ended >= SETUP_CRON_TURN else ""
            return CUT if by == runs.STOP_CLOSED else ""     # 창을 닫은 것은 그만하라는 말이 아니다
        if code == runs.END_KILLED:
            return DIED
        return FAILED if row["status"] == "error" else CUT
    return NOT_STARTED


def nightly_line(crontab, data_dir) -> "tuple[str, Optional[tuple]]":
    """이 계정 crontab 의 켜진 밤 줄 - `(명령, 날마다 뜨는 (시, 분))`. 이 데이터 폴더의 것이 없으면 `("", None)`, 때가
    '날마다 몇 시 몇 분' 꼴이 아니면 그 자리는 None."""

    for line in crontab.ours("nightly"):
        parts = _LINE.match(line.replace(cron_setup.MARKERS["nightly"], ""))
        if parts is None or line.lstrip().startswith("#"):
            continue
        minute, hour, *days, command = (part.strip() for part in parts.groups())
        found = re.search(r"--data-dir\s+(\S+)", command)
        if found and os.path.normpath(found.group(1)) == os.path.normpath(str(data_dir)):
            daily = minute.isdigit() and hour.isdigit() and days == ["*"] * 3
            return command, (int(hour), int(minute)) if daily else None
    return "", None


def cron_has_it(at: Optional[tuple], now: datetime, opened: datetime, closes: datetime) -> bool:
    """밤 줄이 방금 떴거나(잠금을 기다리는 중일 수 있다) 곧 뜨나, 이 시간창에서 뜰 차례가 아직인가."""

    if at is None:
        return False
    last = now.replace(hour=at[0], minute=at[1], second=0, microsecond=0)
    if last > now:
        last -= timedelta(days=1)
    following = last + timedelta(days=1)
    return now - last < LATE or following - now < SOON or (last < opened and following < closes)


def _runs_since(data_dir, opened: datetime) -> list:
    since = opened.astimezone(timezone.utc).isoformat()
    with scan_store.session(data_dir) as conn:
        return conn.execute(
            "SELECT status, started_at, ended_at, end_note, picked FROM scan_runs "
            "WHERE started_at >= ? ORDER BY started_at DESC, rowid DESC", (since,)).fetchall()


def check(data_dir, settings, now: Optional[datetime] = None, crontab=None,
          launch: Optional[Callable[[str], object]] = None) -> str:
    """다시 띄울 일이면 띄우고 까닭 글, 아니면 "". 파일 · DB 를 못 읽으면 예외 - 부른 쪽이 다음 번에 다시 본다."""

    now = now or datetime.now()
    hours = (settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour)
    days_off = scan_window.weekend_through(settings)
    opened = scan_window.window_opened_at(now, *hours, days_off)
    if opened is None or now - opened < LATE:
        return ""
    closes = scan_window.next_window_end(now, hours[1], days_off, hours[0])
    if closes - now < ENOUGH:
        return ""
    if scan_lock.is_locked(data_dir) or loadtest_mark.running(data_dir):
        return ""
    if cron_setup.running_behind(data_dir) is not None:
        return ""
    why = why_over(_runs_since(data_dir, opened), now)
    if not why:
        return ""
    attempts = read_attempts(data_dir, opened)
    if len(attempts.at) >= len(WAIT_MINUTES):
        return ""
    if attempts.at and now - datetime.fromisoformat(attempts.at[-1]) < timedelta(
            minutes=WAIT_MINUTES[len(attempts.at)]):
        return ""
    command, at = nightly_line(crontab or cron_setup.read_crontab(), data_dir)
    if not command or cron_has_it(at, now, opened, closes):
        return ""
    # 먼저 적는다 - 못 적으면 띄우지 않는다 (몇 번째인지 모르는 채 되풀이하지 않게).
    attempts.at.append(now.isoformat(timespec="seconds"))
    atomic.write_json(state_path(data_dir), {"opened": attempts.opened, "at": attempts.at})
    (launch or cron_setup.launch)(command)
    text = f"{WHY_TEXT[why]} - 밤 상세 스캔을 다시 띄웠습니다 (이 시간창에 {len(attempts.at)}번째)"
    logger.warning(text)
    return text
