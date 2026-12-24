"""옛 실행이 왜 끝났나를 다른 기록에서 찾는다 (Qt 없음).

판 2026.12.24.2 부터는 실행이 왜 끝났는지를 스스로 남긴다 (`scan_runs.end_note`). 그 앞의 실행은 상태 이름만 있어
'오류로 끝남' · '사람이 멈춤' 밖에 말할 수 없는데, 판을 올린 바로 그날 사람이 묻는 것은 지난 이레의 밤들이다. 그 밤들의
까닭은 다른 기록에 남아 있다:

- 오류: cron 로그 (`logs/nightly_scan_cron.log` · `daytime_scan_cron.log`) - 끝 줄 `상세 스캔 종료 (run_id=…` 바로 위의
  `[SM E-…] 야간 상세 스캔 중 예외 발생`. 코드의 끝 두 글자가 예외 종류다.
- 멈춤: 창의 안전 중지는 사용 기록 (`usage_events` 의 `scan.stop` - 누가 · 어느 장비), setup_cron 은 `logs/setup_cron.log`
  의 머리 줄 시각, 잠금을 잃은 것은 cron 로그의 경고 줄.

못 찾으면 모른다고 둔다 - 짐작으로 사람 이름을 대지 않는다."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .scan_store import runs

# 로그의 끝을 이만큼까지 (1분 한 줄 · 이레면 1MB 남짓).
TAIL_BYTES = 8_000_000
# 멈추라고 한 때부터 멈출 때까지 - 걷던 폴더는 1초 안에 서지만 `du` 엔진은 폴더 하나(최대 15분)를 마친다.
BEFORE = timedelta(minutes=16)
AFTER = timedelta(minutes=1)
LOOK_UP_LINES = 400

_SETUP = re.compile(r"^== setup_cron 뒤에서 이어 하기 - (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")
_CODE = re.compile(r"\[SM (E(?:-[0-9A-Z]{5}){1,3}-[A-Z]{1,6})")
_COLOR = re.compile(r"\x1b\[[0-9;]*m")

_read: Dict[str, Tuple[tuple, List[str]]] = {}


def _lines(path: Path) -> List[str]:
    """로그 끝의 줄들 - 파일이 그대로면 다시 읽지 않는다. 없으면 빈 것."""

    try:
        info = path.stat()
        key = (info.st_size, info.st_mtime)
        known = _read.get(str(path))
        if known is not None and known[0] == key:
            return known[1]
        with open(path, "rb") as stream:
            stream.seek(max(0, info.st_size - TAIL_BYTES))
            text = stream.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    lines = text.splitlines()
    _read[str(path)] = (key, lines)
    return lines


def _cron_logs(data_dir: Path) -> List[Path]:
    from . import cron_setup

    return [Path(data_dir) / "logs" / cron_setup.LOGS[key] for key in ("nightly", "daytime")]


def find(conn: sqlite3.Connection, data_dir: Path, run_id: str, status: str,
         ended: Optional[datetime]) -> Tuple[str, str]:
    """`(까닭, 세부)` - `scan_runs.end_note` 와 같은 꼴. 못 찾으면 `("", "")`. `ended` 는 현지 시각."""

    if status == "error":
        return _error(data_dir, run_id)
    if status == "stopped" and ended is not None:
        return _stopped(conn, data_dir, run_id, ended)
    return "", ""


def _error(data_dir: Path, run_id: str) -> Tuple[str, str]:
    for path in _cron_logs(data_dir):
        lines = _lines(path)
        for index in range(len(lines) - 1, -1, -1):
            if f"run_id={run_id}" not in lines[index]:
                continue
            for line in reversed(lines[max(0, index - LOOK_UP_LINES):index]):
                found = _CODE.search(_COLOR.sub("", line))
                if found is not None:
                    code = found.group(1)
                    return runs.END_ERROR, f"{code} {_kind(code)} - 자리는 logs/{path.name}"
            break
    return "", ""


def _kind(code: str) -> str:
    """코드 끝 글자의 예외 종류 - `OE` -> `OperationalError`. 여럿이면 다."""

    from . import feedback

    return " · ".join(feedback._known_types().get(code.rsplit("-", 1)[-1], [])[:2]) or code.rsplit("-", 1)[-1]


def _stopped(conn: sqlite3.Connection, data_dir: Path, run_id: str, ended: datetime) -> Tuple[str, str]:
    from . import scan_window, usage_log

    since, until = ended - BEFORE, ended + AFTER
    rows = conn.execute(
        "SELECT happened_at, user_name, host_name FROM usage_events WHERE action = ? ORDER BY id DESC LIMIT 200",
        (usage_log.SCAN_STOPPED,)).fetchall()
    for happened, user, host in rows:
        moment = scan_window.local_time_of(happened)
        if moment is not None and since <= moment <= until:
            return runs.END_STOP, f"{runs.STOP_GUI} " + "@".join(part for part in (user, host) if part)
    from . import cron_setup

    for line in reversed(_lines(Path(cron_setup.behind_log(data_dir)))):
        found = _SETUP.match(line)
        if found is None:
            continue
        moment = datetime.strptime(found.group(1), "%Y-%m-%d %H:%M:%S")
        if since <= moment <= until:
            return runs.END_STOP, f"{runs.STOP_SETUP_CRON} "
        if moment < since:
            break
    for path in _cron_logs(data_dir):
        if any("잠금을 잃었습니다" in line and run_id in line for line in _lines(path)):
            return runs.END_LOCK_LOST, ""
    return "", ""
