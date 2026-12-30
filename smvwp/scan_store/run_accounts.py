"""한 실행이 계정마다 무엇을 했나 (`scan_run_accounts`) - 요약 탭 '지난밤' (`night_story`).

2026-12-16 사용자 "요약엔 지난밤 뭘 했는지를 더 잘 보여 줬으면" · "왜 밤에 백업 계정만 도는 것 같지" ·
"한 계정만 도는 것도 이상함". 실행 기록(`scan_runs`)은 실행 하나에 한 줄이라 언제 · 어떻게 끝났나까지만
말했다. 어느 계정을 어느 몫(프로젝트 · 백업)으로 왜 그 차례에, 어느 갈래(볼륨 묶음)에서 몇 시부터 몇 시까지
돌았는지는 cron 로그에만 있었고 창은 그것을 못 본다.

- 실행을 시작할 때 도는 차례대로 깐다 (`plan`, 상태 `planned`) - 끝까지 못 미친 계정도 남는다.
- 계정을 시작할 때 `running` + 시작 시각, 끝낼 때 결과 + 끝 시각 + 그사이 잰 폴더 수 (`started` · `ended`).
  체크포인트의 `scanned_at` 과 같은 시계(UTC ISO)라 '그사이' 를 체크포인트로 센다.
- 쓰다 실패해도 스캔은 계속한다 - 부르는 쪽이 감싼다 (`nightly_scan._journal`).
- 실행 기록을 지울 때 함께 지운다 (`prune_runs`).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Iterable, List, Optional

from .db import utc_now_iso

SHARE_PROJECT = "project"
SHARE_BACKUP = "backup"

PLANNED = "planned"      # 차례만 깔림 - 그 실행이 끝까지 못 미쳤다
RUNNING = "running"      # 시작했는데 끝 기록이 없다 - 프로세스가 죽었거나 아직 도는 중
DONE = "done"            # 그 바퀴를 끝냄
INTERRUPTED = "interrupted"  # 아침 · 멈춤 요청으로 멈춤 - 다음 실행이 잇는다
UNAVAILABLE = "unavailable"  # 계정 경로를 못 봐 건너뜀
FAILED = "error"         # 다 비웠다는데 대기가 남음 등
SKIPPED = "skipped"      # 이 밤에 이미 끝내 건너뜀

# 끝난 까닭 (`note` 열의 '|' 앞) - 화면이 제 말로 바꾼다 (`night_story`).
NOTE_ERROR = "error"                  # 계정을 재다 예외 - 세부는 예외 글
NOTE_CHECKPOINT = "checkpoint"        # 체크포인트 하나를 못 넣어 그 계정을 멈춤 - 세부는 자리 · 예외
NOTE_LANE_DIED = "lane_died"          # 그 갈래(볼륨 프로세스)가 죽음 - 세부는 끝 코드
NOTE_NO_END = "no_end"                # 끝을 적지 못함 (실행이 끝날 때 아직 도는 중으로 남음)
NOTE_PROJECTS_FIRST = "projects_first"  # 옛 기록 (판 .26.2 까지) - 못 끝낸 프로젝트가 있어 백업 차례를 열지 않음
NOTE_RESTARTED = "restarted"          # 갈래가 죽은 뒤 새 프로세스로 이어 돔
NOTE_BACKUP_DAY = "backup_day"        # 옛 기록 (판 .18.3 ~ .26.2) - 평일 밤에는 백업을 열지 않던 규칙
NOTE_NO_ROOTS = "no_roots"            # 백업 계정인데 계정 설정에 담기는 위치가 없어 재지 않음
NOTE_CHARS = 300

# 아직 어느 갈래도 집지 않은 계정의 갈래 번호 (판 .24.1 부터 - 그 앞 판은 실행을 시작할 때 갈래를 정했다).
LANE_OPEN = -1


def note_text(code: str, detail: str = "") -> str:
    """`note` 열에 넣을 글 - `코드|세부` (세부는 한 줄, 길이 제한)."""

    detail = " ".join(str(detail or "").split())
    return (f"{code}|{detail}" if detail else code)[:NOTE_CHARS]


def split_note(note) -> "tuple[str, str]":
    """`(코드, 세부)` - 비었으면 `("", "")`."""

    text = str(note or "")
    code, _sep, detail = text.partition("|")
    return code, detail


@dataclass
class Clock:
    """계정 하나가 그 실행에서 시간을 어디에 썼나, 그동안 몇 개를 읽었나 (`detail_scan.begin_clock` 부터 모은다)."""

    items: int = 0                         # 읽은 파일 + 폴더
    files: Optional[int] = None            # 읽은 파일 - 순회 엔진만 센다 (`du` 면 모른다)
    kept_files: Optional[int] = None       # 그 가운데 폴더 기억에서 꺼낸 것 (백업 계정)
    measured_files: Optional[int] = None   # 그 가운데 결과가 된 것 - 15분에 끊긴 폴더는 못 끝낸 곳을 다시 읽는다
    walk_seconds: float = 0.0              # 걸은 시간 (안전장치로 선 동안은 뺀 것)
    save_seconds: float = 0.0
    wait_seconds: float = 0.0
    held_seconds: float = 0.0              # 안전장치로 선 시간 (폴더 사이 · 걷던 자리)
    note: str = ""   # 체크포인트를 못 넣어 멈췄으면 그 까닭 (`note_text`)


@dataclass
class PlanRow:
    account_id: str
    account_name: str
    position: int
    phase: int            # 0 = 이 시간대의 몫, 1 = 뒤 몫 (밤은 몫이 비운 갈래에서, 낮은 몫이 다 끝난 뒤)
    lane: int             # 갈래 번호 - 빈 갈래가 집어 가므로 깔 때는 `LANE_OPEN` (시작할 때 적는다)
    volume: str           # 그 계정이 올라탄 볼륨 (`paths.volume_key`)
    share: str            # SHARE_PROJECT | SHARE_BACKUP
    reason: str           # `scan_order.REASON_*`
    deferred: bool        # 뒤 몫으로 미뤘나
    status: str = PLANNED


def plan(conn: sqlite3.Connection, run_id: str, rows: Iterable[PlanRow]) -> int:
    """이 실행이 돌 차례를 깐다. 같은 실행 · 계정이 있으면 바꾼다."""

    count = 0
    for row in rows:
        conn.execute(
            "INSERT OR REPLACE INTO scan_run_accounts (run_id, account_id, account_name, position, phase, "
            "lane, volume, share, reason, deferred, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, row.account_id, row.account_name, int(row.position), int(row.phase), int(row.lane),
             row.volume, row.share, row.reason, 1 if row.deferred else 0, row.status),
        )
        count += 1
    conn.commit()
    return count


def started(conn: sqlite3.Connection, run_id: str, account_id: str, at: Optional[str] = None,
            lane: Optional[int] = None) -> str:
    """계정을 시작했다 - 시작 시각 (UTC ISO) 을 돌려준다 (끝낼 때 '그사이' 를 셀 기준).

    `lane` 은 그 계정을 집은 갈래 - 차례를 깔 때는 모른다 (`LANE_OPEN`). 이 실행에서 한 번 못 끝내 다시
    재는 것이면 앞서 적은 끝 시각과 까닭은 지운다."""

    at = at or utc_now_iso()
    conn.execute(
        "UPDATE scan_run_accounts SET status = ?, started_at = ?, ended_at = NULL, note = NULL, "
        "lane = COALESCE(?, lane) WHERE run_id = ? AND account_id = ?",
        (RUNNING, at, lane, run_id, account_id),
    )
    conn.commit()
    return at


def ended(conn: sqlite3.Connection, run_id: str, account_id: str, status: str, generation: Optional[int],
          since: Optional[str], at: Optional[str] = None, note: Optional[str] = None,
          clock: Optional[Clock] = None) -> None:
    """계정을 끝냈다 - 결과와 그사이 잰 폴더 (끝냄 · 못 잼 · 일부만) · 그 바퀴에 남은 폴더,
    끝난 까닭(`note`)과 시간을 어디에 썼나(`clock`)."""

    at = at or utc_now_iso()
    done = failed = partial = left = None
    if generation is not None:
        if since:
            row = conn.execute(
                "SELECT SUM(status = 'done'), SUM(status = 'error'), "
                "SUM(status = 'done' AND error_message IS NOT NULL) FROM scan_checkpoints "
                "WHERE account_id = ? AND kind = 'baseline' AND generation = ? AND scanned_at >= ?",
                (account_id, int(generation), since),
            ).fetchone()
            done, failed, partial = (int(value or 0) for value in row)
        left = int(conn.execute(
            "SELECT COUNT(*) FROM scan_checkpoints WHERE account_id = ? AND kind = 'baseline' "
            "AND generation = ? AND status = 'pending'",
            (account_id, int(generation)),
        ).fetchone()[0] or 0)
    conn.execute(
        "UPDATE scan_run_accounts SET status = ?, ended_at = ?, done_dirs = ?, failed_dirs = ?, "
        "partial_dirs = ?, left_dirs = ?, note = ?, items = ?, files = ?, kept_files = ?, measured_files = ?, "
        "walk_seconds = ?, save_seconds = ?, wait_seconds = ?, held_seconds = ? WHERE run_id = ? AND account_id = ?",
        (status, at, done, failed, partial, left, note, *_clock_columns(clock), run_id, account_id),
    )
    conn.commit()


def _clock_columns(clock: Optional[Clock]) -> tuple:
    if clock is None:
        return (None,) * 8
    return (int(clock.items), clock.files, clock.kept_files, clock.measured_files,
            *(round(float(seconds), 1) for seconds in (
                clock.walk_seconds, clock.save_seconds, clock.wait_seconds, clock.held_seconds)))


def interrupt_running(conn: sqlite3.Connection, run_id: str) -> int:
    """실행이 밖에서 멈췄다 (창을 닫음) - 재던 계정들을 '다음에 이어서' 로. 끊긴 것(프로세스가 죽음)과 가른다."""

    count = conn.execute(
        "UPDATE scan_run_accounts SET status = ?, ended_at = ? WHERE run_id = ? AND status = ?",
        (INTERRUPTED, utc_now_iso(), run_id, RUNNING)).rowcount
    conn.commit()
    return count


def set_note(conn: sqlite3.Connection, run_id: str, account_ids: Iterable[str], note: str,
             only_status: Optional[str] = None, ended_at: Optional[str] = None) -> int:
    """그 계정들의 줄에 까닭을 적는다 (이미 있는 까닭은 그대로). `only_status` 면 그 상태인 줄만,
    `ended_at` 이면 끝 시각이 빈 줄에 그것도."""

    count = 0
    for account_id in account_ids:
        sql = ("UPDATE scan_run_accounts SET note = COALESCE(note, ?), "
               "ended_at = COALESCE(ended_at, ?) WHERE run_id = ? AND account_id = ?")
        args = [note, ended_at, run_id, account_id]
        if only_status is not None:
            sql += " AND status = ?"
            args.append(only_status)
        count += conn.execute(sql, args).rowcount
    conn.commit()
    return count


def index_done(conn: sqlite3.Connection, run_id: str, account_id: str, seconds: float) -> None:
    """바퀴를 끝내고 이름 목록(찾기 색인)을 잇는 데 걸린 시간."""

    conn.execute("UPDATE scan_run_accounts SET index_seconds = ? WHERE run_id = ? AND account_id = ?",
                 (round(float(seconds), 1), run_id, account_id))
    conn.commit()


def statuses(conn: sqlite3.Connection, run_id: str) -> dict:
    """`{계정: 상태}` - 부모가 갈래의 남은 계정을 가릴 때 (`nightly_scan`)."""

    return {row[0]: row[1] for row in conn.execute(
        "SELECT account_id, status FROM scan_run_accounts WHERE run_id = ?", (run_id,))}


def hourly(conn: sqlite3.Connection, account_id: str, since: str, until: Optional[str] = None) -> List[tuple]:
    """그 계정이 `since` ~ `until` (UTC ISO) 에 끝낸 폴더를 시간마다 - `[(UTC 'YYYY-MM-DDTHH', 폴더, KB)]`.

    체크포인트의 `scanned_at` 으로 센다 - 실행 줄이 끝을 못 남겼어도(끊김) 그사이 한 일이 보인다."""

    sql = ("SELECT substr(scanned_at, 1, 13) AS hour, COUNT(*), SUM(COALESCE(size_kb, 0)) "
           "FROM scan_checkpoints WHERE account_id = ? AND kind = 'baseline' AND status = 'done' "
           "AND scanned_at >= ?")
    args = [account_id, since]
    if until:
        sql += " AND scanned_at <= ?"
        args.append(until)
    sql += " GROUP BY hour ORDER BY hour"
    return [(str(row[0]), int(row[1] or 0), int(row[2] or 0)) for row in conn.execute(sql, args)]


def rows(conn: sqlite3.Connection, run_id: str) -> List[sqlite3.Row]:
    """그 실행의 계정들 - 차례대로."""

    return conn.execute(
        "SELECT * FROM scan_run_accounts WHERE run_id = ? ORDER BY position, account_name",
        (run_id,),
    ).fetchall()


def prune(conn: sqlite3.Connection) -> int:
    """실행 기록이 지워진 줄을 지운다 (`prune_runs` 뒤)."""

    cursor = conn.execute(
        "DELETE FROM scan_run_accounts WHERE run_id NOT IN (SELECT run_id FROM scan_runs)"
    )
    return cursor.rowcount
