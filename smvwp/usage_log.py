"""누가 이 도구를 어떻게 쓰는지 남긴다 (Qt 없음).

## 왜 필요한가

이 도구를 어떻게 안착시킬지가 아직 미지수다 - 몇 명이 쓸지, 무엇을 보러
들어오는지, 스캔을 직접 돌리는 사람이 있는지. 그 답을 감으로 정하면 아무도
안 쓰는 기능에 공을 들이게 된다.

물어봐서 알 수 있는 것이 아니다. 사람은 자기가 무엇을 얼마나 쓰는지 잘
기억하지 못하고, 특히 "안 쓰는 것"은 화제에 오르지도 않는다. 그래서 쓰는
순간을 그때그때 남긴다.

## 무엇을 남기고 무엇을 안 남기는가

**굵직한 행동만** 남긴다 - 창을 열었다, 스캔을 손으로 돌렸다, 보고서를 봤다.
탭을 옮기거나 표를 정렬한 것까지 남기면 행 수만 불고, 정작 알고 싶은 "이
사람이 무엇을 하러 들어왔나"는 그 잡음에 묻힌다.

데이터 디렉터리가 NFS 라 쓰기 한 번이 왕복이다. 굵직한 것만 남기면 사람 하나가
하루에 몇 줄이므로 부담이 되지 않는다.

**내용은 남기지 않는다.** 검색을 했다는 사실은 남기지만 무엇을 검색했는지는
남기지 않는다. 어느 계정을 봤는지 정도는 운영에 필요해서 남기되, 그 이상
들여다볼 이유가 없다.

## 실패해도 조용히 넘어간다

기록은 부가 정보다. DB 가 잠겨 있거나 디렉터리가 안 보인다고 해서 사람이
하려던 일이 막히면 본말이 뒤집힌다. 여기서는 어떤 예외도 밖으로 내지 않는다.
"""

from __future__ import annotations

import getpass
import logging
import os
import queue
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 남기는 행동들. 문자열을 직접 쓰지 않고 여기를 거치게 해서, 나중에 집계할 때
# 오타로 갈라진 항목이 생기지 않게 한다.
GUI_OPENED = "gui.open"
SCAN_STARTED = "scan.manual"        # 사람이 버튼으로 시작한 스캔
SCAN_STOPPED = "scan.stop"
REPORT_VIEWED = "report.open"
SEARCH_USED = "search.open"
ACCOUNTS_OPENED = "accounts.open"
ACCOUNT_CHANGED = "accounts.change"
TREE_VIEWED = "tree.open"
LOAD_VIEWED = "load.open"
# 계정 하나를 파고든 것. "몇 명이 쓰는가" 만큼이나 "무엇을 보러 오는가" 가
# 궁금하므로, 목록을 훑고 마는 것과 계정을 열어 보는 것을 갈라 센다.
ACCOUNT_VIEWED = "account.detail"
# "무엇부터 할까" 줄을 눌러 안내를 연 것. detail 에 종류(full, no_backup ...)를
# 남긴다 - 어떤 경고가 실제로 사람을 움직이는지가 여기서 보인다.
GUIDE_OPENED = "priority.open"
# 데이터 폴더 창을 연 것.
DATA_VIEWED = "data.open"
# 새로고침(지금 수집)을 누른 것.
REFRESHED = "collect.manual"
# 경로 표에서 - 터미널을 연 것, 목록 보기, 파일로 저장 (detail 에 어느 표인지).
TERMINAL_OPENED = "paths.terminal"
LIST_VIEWED = "paths.list"
LIST_SAVED = "paths.save"
# 주인별 정리 부탁 목록을 만든 것 (detail 에 주인 수).
OWNERS_ASKED = "paths.owners"
# 사람별(모든 계정) 리포트를 연 것 (detail: one / all).
PEOPLE_REPORTED = "people.report"

# `diagnose` 가 보여 줄 이름. 여기 없는 행동도 세지만, 여기 있는데 한 번도 안 쓰인 것은
# "안 쓰임" 으로 따로 보인다 - 화제에 오르지 않는 것이 가장 알고 싶은 것이다.
LABELS = {
    GUI_OPENED: "창 열기",
    REFRESHED: "새로고침",
    ACCOUNT_VIEWED: "계정 상세",
    GUIDE_OPENED: "무엇부터 할까",
    TREE_VIEWED: "폴더 펼쳐 보기",
    TERMINAL_OPENED: "경로에서 터미널",
    LIST_VIEWED: "목록 보기",
    LIST_SAVED: "목록 저장",
    OWNERS_ASKED: "주인별 정리 부탁",
    PEOPLE_REPORTED: "사람별 리포트",
    SCAN_STARTED: "스캔 손으로 시작",
    SCAN_STOPPED: "스캔 멈춤",
    REPORT_VIEWED: "보고서",
    ACCOUNTS_OPENED: "계정 관리 창",
    ACCOUNT_CHANGED: "계정 바꿈",
    LOAD_VIEWED: "서버 부하 창",
    DATA_VIEWED: "데이터 폴더 창",
    SEARCH_USED: "검색",
}

# 기록을 얼마나 보관하는가.
#
# 행 하나가 수십 바이트고 하루에 몇 줄뿐이라 오래 둬도 부담이 없다. 오히려
# 짧게 두면 "작년보다 늘었나" 같은 것을 영영 못 본다.
DEFAULT_RETENTION_DAYS = 365

# 보기 전용 창은 사용 기록을 남기지 않는다 (`smvwp_cli.gui_start` 가 끈다). 기록은 스캔 DB
# 에 쓰는 일이라, 쓸 수 없는 폴더에서는 실패만 쌓이고 쓸 수 있어도 그동안 남의 읽기를 막는다.
_enabled = True


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)


def current_user() -> str:
    """지금 이 프로그램을 돌리는 사용자.

    `getpass.getuser()` 는 환경변수를 먼저 보므로 cron 처럼 환경이 빈 곳에서
    실패할 수 있다. 그때는 uid 라도 남긴다 - 빈칸보다는 낫다."""

    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover - 환경이 비었을 때
        try:
            return str(os.getuid())
        except AttributeError:   # Windows
            return "unknown"


def current_host() -> str:
    try:
        return socket.gethostname()
    except Exception:  # pragma: no cover - 방어적 처리
        return "unknown"


def record(
    data_dir: Path,
    action: str,
    detail: Optional[str] = None,
    user: Optional[str] = None,
) -> bool:
    """행동 하나를 남긴다. 남겼으면 True.

    **어떤 예외도 밖으로 내지 않는다.** 기록은 부가 정보라, 이것 때문에 사람이
    하려던 일이 막히면 본말이 뒤집힌다."""

    if not _enabled:
        return False
    try:
        from . import scan_store

        with scan_store.session(Path(data_dir)) as conn:
            conn.execute(
                "INSERT INTO usage_events "
                "(happened_at, user_name, host_name, action, detail) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    datetime.now(timezone.utc).isoformat(),
                    user or current_user(),
                    current_host(),
                    action,
                    detail,
                ),
            )
            conn.commit()
        return True
    except Exception:
        logger.debug("사용 기록 실패 (%s)", action, exc_info=True)
        return False


# -- 화면에서 부르는 기록 ----------------------------------------------------
#
# 화면은 기다리지 않는다. `record` 는 부른 자리에서 스캔 DB 에 연결해 쓰고
# 커밋하는데, 데이터 디렉터리가 NFS 면 그것이 왕복 여러 번이고, 그 순간 다른
# 작업(수집, 스캔 상태 읽기, 야간 스캔)이 DB 를 잡고 있으면 최대 잠금 대기
# 시간만큼 걸린다. 버튼마다 그만큼 창이 굳었다. 그래서 화면은 줄에 맡기기만 하고,
# 뒤의 스레드 하나가 모아서 한 번에 쓴다.

_pending: "queue.Queue[tuple]" = queue.Queue()
_writer: Optional[threading.Thread] = None
_writer_guard = threading.Lock()


def record_soon(
    data_dir: Path,
    action: str,
    detail: Optional[str] = None,
    user: Optional[str] = None,
) -> None:
    """행동 하나를 남기도록 맡긴다. 기다리지 않는다 (화면용).

    시각과 사람은 맡기는 순간의 것이다. 창을 닫을 때 `flush` 로 남은 것을 쓴다."""

    if not _enabled:
        return
    _pending.put((
        Path(data_dir),
        datetime.now(timezone.utc).isoformat(),
        user or current_user(),
        current_host(),
        action,
        detail,
    ))
    global _writer
    with _writer_guard:
        if _writer is None or not _writer.is_alive():
            _writer = threading.Thread(target=_drain, name="smvwp-usage-log", daemon=True)
            _writer.start()


# 데이터 폴더를 모르는 곳(경로 표 같은 작은 부품)이 남길 때 쓰는 폴더. 창이 정한다.
_default_dir: Optional[Path] = None


def use_dir(data_dir: Optional[Path]) -> None:
    """`note` 가 쓸 데이터 폴더 (큰 창이 열릴 때)."""

    global _default_dir
    _default_dir = Path(data_dir) if data_dir is not None else None


def note(action: str, detail: Optional[str] = None) -> None:
    """`record_soon` 과 같되 폴더는 `use_dir` 로 정해 둔 것. 정한 적이 없거나 폴더가
    없어졌으면 아무것도 안 한다 (기록은 부가 정보다)."""

    target = _default_dir
    if target is None or not target.is_dir():
        return
    record_soon(target, action, detail)


def flush(timeout: float = 2.0) -> bool:
    """맡긴 기록을 다 쓸 때까지 기다린다 (창을 닫을 때). 다 썼으면 True."""

    deadline = time.monotonic() + timeout
    while _pending.unfinished_tasks:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def _drain() -> None:
    while True:
        batch = [_pending.get()]
        while True:
            try:
                batch.append(_pending.get_nowait())
            except queue.Empty:
                break
        try:
            _write(batch)
        finally:
            for _ in batch:
                _pending.task_done()


# 사용 기록은 부가 정보라 남을 막지 않는다 (2026-12-07 실기 `쓰기 잠금을 오래 쥠: 16.3초 -
# usage_log._write`).
#
# 데이터 폴더가 NFS 면 DB 는 롤백 저널이라, commit 은 읽는 쪽이 모두 놓기를 기다린다. 그
# 사이 쓰는 쪽이 쥔 잠금(PENDING) 때문에 **새 읽기도 못 들어온다** - 다른 PC 의 창, 수집기,
# 스캔이 다 같이 선다. 기본 기다림(30초)을 사용 기록 한 줄이 쓰면 안 된다. 잠깐만
# 기다리고 안 되면 놓았다가(되돌리기) 조금 뒤에 다시 한다.
BUSY_MS = 2000
RETRY_SECONDS = 3.0
ATTEMPTS = 5


def _insert(data_dir: Path, rows) -> None:
    from . import scan_store

    with scan_store.session(data_dir) as conn:
        conn.execute(f"PRAGMA busy_timeout = {int(BUSY_MS)}")
        try:
            conn.executemany(
                "INSERT INTO usage_events "
                "(happened_at, user_name, host_name, action, detail) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )
            conn.commit()
        except Exception:
            # commit 이 못 끝나면 잠금을 쥔 채 남는다 - 바로 놓아야 남이 읽는다.
            if conn.in_transaction:
                conn.rollback()
            raise


def _write(batch) -> None:
    from . import sqlite_db

    by_dir = {}
    for data_dir, *row in batch:
        by_dir.setdefault(data_dir, []).append(tuple(row))
    for data_dir, rows in by_dir.items():
        for attempt in range(1, ATTEMPTS + 1):
            try:
                _insert(data_dir, rows)
                break
            except Exception as exc:
                if sqlite_db.is_busy(exc) and attempt < ATTEMPTS:
                    time.sleep(RETRY_SECONDS)
                    continue
                # 기록은 부가 정보다 - 남기지 못했다는 것만 남긴다. 잠겨서 못 한 것은 손쓸 일이
                # 아니라 경고로 올리지 않는다 (2026-12-08 실기 W-SJ5BH 둘 - 누가 쥐었나는
                # `쓰기 잠금을 오래 쥠` 코드가 말한다).
                if sqlite_db.is_busy(exc):
                    logger.info("사용 기록 %d건을 남기지 못했습니다 (스캔 DB 잠김)", len(rows))
                else:
                    logger.warning("사용 기록 %d건을 남기지 못했습니다", len(rows), exc_info=True)
                break
