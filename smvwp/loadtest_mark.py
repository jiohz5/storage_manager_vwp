"""부하 시험이 도는 동안 데이터 폴더에 두는 표시 - 매시 뜨는 낮 cron 스캔이 비켜 선다 (2026-12-13).

깊은 시험은 한 시간 남짓 돈다. 부하 시험은 상세 스캔이 돌면 걸지 않고, 도중에 스캔이 시작되면
그 자리에서 멈춘다 (실기 T1211.4 가 6단계에서 멈춘 까닭). 그런데 판 .13.1 부터 낮에는 백업 계정을
재므로 평일 낮에는 매시 뜨는 낮 스캔이 돌고 있을 때가 많다 - 그래서 시험이 도는 동안은 낮 cron
실행(`nightly_scan.TRIGGER_DAYTIME`)이 이 표시를 보고 그 시각을 건너뛴다. 시험이 끝나면 다음
정시부터 다시 돈다. 밤 실행(22시에 한 번 뜬다)은 건너뛰면 그 밤을 통째로 잃으므로 보지 않는다.

여러 장비가 데이터 폴더를 같이 쓴다 - 표시에는 장비 · PID · 마지막 맥박을 적는다. 맥박이
`STALE_SECONDS` 넘게 멈췄거나, 이 장비의 것인데 그 PID 가 죽었으면 없는 것으로 친다 (시험이
죽어도 낮 스캔이 영영 서지 않게)."""

from __future__ import annotations

import json
import logging
import os
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import atomic

logger = logging.getLogger(__name__)

# 맥박이 이만큼 멈추면 죽은 시험의 표시로 본다 - 시험은 3초마다 재므로 넉넉하다.
STALE_SECONDS = 180.0
# 맥박을 다시 적는 간격 (NFS 위 파일이라 3초 표본마다 쓰지 않는다).
BEAT_SECONDS = 30.0


def mark_path(data_dir: Path) -> Path:
    return Path(data_dir) / "view" / "loadtest_running.json"


def _host() -> str:
    return socket.gethostname()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Mark:
    """시험 하나의 표시 - `write()` 로 놓고, `beat()` 을 자주 불러 맥박을 잇고, `clear()` 로 걷는다.

    쓰기가 실패해도(읽기 전용 · NFS 잠깐 끊김) 시험은 그대로 건다 - 표시는 낮 스캔을 비키게 하는
    덤이다."""

    def __init__(self, data_dir: Path, deep: bool = False,
                 clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = _utc_now):
        self._path = mark_path(data_dir)
        self._deep = bool(deep)
        self._clock = clock
        self._now = now
        self._started_at: Optional[str] = None
        self._last: Optional[float] = None

    def write(self) -> None:
        stamp = self._now().isoformat()
        if self._started_at is None:
            self._started_at = stamp
        body = {"host": _host(), "pid": os.getpid(), "deep": self._deep,
                "started_at": self._started_at, "beat_at": stamp}
        self._last = self._clock()
        try:
            atomic.write_json(self._path, body)
        except OSError:
            logger.debug("부하 시험 표시를 못 썼습니다", exc_info=True)

    def beat(self) -> None:
        if self._last is None or self._clock() - self._last >= BEAT_SECONDS:
            self.write()

    def clear(self) -> None:
        """우리가 놓은 표시만 걷는다 - 그사이 다른 장비 · 프로세스의 시험이 덮어썼으면 그대로 둔다."""

        self._last = None
        raw = _read(self._path)
        if raw is None or raw.get("host") != _host() or raw.get("pid") != os.getpid():
            return
        try:
            self._path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.debug("부하 시험 표시를 못 걷었습니다", exc_info=True)


def _read(path: Path) -> Optional[dict]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _parse(text) -> Optional[datetime]:
    try:
        value = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def running(data_dir: Path, now: Optional[datetime] = None) -> Optional[dict]:
    """지금 도는 부하 시험의 표시 (장비 · pid · started_at · beat_at · deep), 없거나 죽은 것이면 None."""

    from . import scan_lock

    raw = _read(mark_path(data_dir))
    if raw is None:
        return None
    beat = _parse(raw.get("beat_at"))
    if beat is None:
        return None
    age = ((now or _utc_now()) - beat).total_seconds()
    if age > STALE_SECONDS:
        return None
    if raw.get("host") == _host():
        try:
            pid = int(raw.get("pid") or 0)
        except (TypeError, ValueError):
            return None
        if pid <= 0 or not scan_lock._pid_alive(pid):
            return None
    return raw


def describe(raw: dict) -> str:
    """'장비 grokbot · PID 123 · 깊은 시험' - 낮 cron 로그 한 줄에."""

    kind = "깊은 시험" if raw.get("deep") else "부하 시험"
    return f"장비 {raw.get('host') or '?'} · PID {raw.get('pid') or '?'} · {kind}"
