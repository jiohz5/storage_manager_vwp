"""DB 잠김 기록 - 누가 오래 붙잡았고, 기다린 쪽은 무엇을 했나 (Qt 없음).

2026-12-23 사용자 "왜 잠긴 거고, 그걸 넘어가거나 스킵 후에 리포트하거나 조치를 뭘 했고 이런 게 있어야".
잠김은 붙잡은 쪽과 기다린 쪽이 **다른 프로세스**라, 한쪽 로그만으로는 까닭을 알 수 없었다. 모두가
`<데이터>/logs/dblock-<장비>.jsonl` 에 한 줄씩 남기고 (`loadguard.Journal` 과 같은 방식), 오류 보고가
시각으로 짝지어 읽는다 (`error_report.lock_item`).

- `hold`: `HOLD_SECONDS` 넘게 잠금을 쥠 (쓰기 · 읽기) - 어느 코드가 몇 초. 쓰기의 `commit` 은 그중 커밋에 든 초로, 거의
  읽는 쪽이 끝나기를 기다린 것이다 (그 읽기도 `hold` 로 남는다).
- `wait`: 잠겨 있어 쉬었다 다시 함. `later`: 폴더 하나를 맨 뒤로 미룸. `skip`: 그 폴더를 이 실행에서는 건너뜀.
- `again`: 계정을 이어서 잼 (`round` 0 - 그 자리에서, 1 부터 - 같은 갈래의 다른 계정을 다 돈 뒤).
- `recovered`: 다시 해서 끝냄. `left`: 끝내 못 함 - 다음 실행이 잇는다.

DB 가 잠겼을 때 쓰는 것이라 DB 에 적지 않는다. 못 써도 스캔은 계속한다."""

from __future__ import annotations

import json
import logging
import multiprocessing
import os
import socket
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

HOLD_SECONDS = 3.0
MAX_BYTES = 1_000_000
GLOB = "dblock-*.jsonl"
HOLD, WAIT, LATER, SKIP, AGAIN, RECOVERED, LEFT = "hold", "wait", "later", "skip", "again", "recovered", "left"
_LOCK = threading.Lock()


def host_name() -> str:
    return socket.gethostname().split(".")[0] or "host"


def path_for(data_dir: Path) -> Path:
    return Path(data_dir) / "logs" / f"dblock-{host_name()}.jsonl"


def role() -> str:
    """이 프로세스가 무엇인가 - `scan` · `collect` · `gui` … (CLI 의 명령 이름)."""

    if multiprocessing.parent_process() is not None:
        return "scan"      # 갈래마다 띄운 스캔 자식 (`nightly_scan._run_lane_job`)
    if Path(sys.argv[0] or "").name == "smvwp_cli.py":
        return next((arg for arg in sys.argv[1:] if not arg.startswith("-")), "gui")
    return "?"


def write(data_dir: Optional[Path], kind: str, **fields) -> None:
    if data_dir is None:
        return
    event = {"at": datetime.now(timezone.utc).isoformat(), "kind": kind, "host": host_name(),
             "pid": os.getpid(), "role": role(), "thread": threading.current_thread().name, **fields}
    path = path_for(data_dir)
    try:
        with _LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > MAX_BYTES:
                os.replace(str(path), str(path) + ".1")
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    except (OSError, ValueError):     # ValueError - 넣을 수 없는 글 (UTF-8 이 아닌 이름)
        logger.debug("잠김 기록을 쓰지 못했습니다: %s", path, exc_info=True)


def read(data_dir: Path, days: float = 7.0, now: Optional[datetime] = None) -> List[dict]:
    """모든 장비의 기록에서 최근 `days` 일 - 오래된 것부터 (`_at` 은 시각)."""

    logs = Path(data_dir) / "logs"
    since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    out = []
    for path in sorted(logs.glob(GLOB + ".1")) + sorted(logs.glob(GLOB)):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
                event["_at"] = datetime.fromisoformat(event["at"])
            except (ValueError, KeyError, TypeError):
                continue
            if event["_at"] >= since:
                out.append(event)
    out.sort(key=lambda event: event["_at"])
    return out


def holders_of(wait: dict, holds: List[dict], timeout: float) -> List[dict]:
    """그 기다림과 때가 겹치는 붙잡음 - 기다린 쪽은 `timeout` 초를 기다린 뒤에 적는다."""

    end = wait["_at"]
    start = end - timedelta(seconds=timeout)
    return [hold for hold in holds
            if (hold["host"], hold["pid"], hold.get("thread")) != (wait["host"], wait["pid"], wait.get("thread"))
            and hold["_at"] >= start and hold["_at"] - timedelta(seconds=float(hold.get("seconds") or 0)) <= end]
