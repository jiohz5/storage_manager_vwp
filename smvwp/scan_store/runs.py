"""실행 이력 (`scan_runs`) 과 스캔 중 리소스 시계열 (`scan_load_samples`).

한 밤의 실행 하나가 행 하나다. 언제 돌았고, 어떻게 끝났고, 그동안 이 장비를
얼마나 썼는지.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from .db import utc_now_iso


# -- 실행 이력 -----------------------------------------------------------

def start_run(conn: sqlite3.Connection, run_id: str, triggered_by: str) -> None:
    conn.execute(
        "INSERT INTO scan_runs (run_id, triggered_by, started_at, status) VALUES (?, ?, ?, 'running')",
        (run_id, triggered_by, utc_now_iso()),
    )
    conn.commit()


# 실행이 끝난 까닭 (`end_note` 열의 '|' 앞) - 화면이 제 말로 바꾼다 (`run_history`).
END_WINDOW = "window"            # 밤 시간창이 끝남 (06시) - 재던 계정은 다음 밤이 잇는다
END_NIGHT_OPENS = "night_opens"  # 낮 실행 - 22시가 되어 밤 실행에 자리를 넘김
END_LEFT = "left"                # 시간이 남았는데 못 끝낸 계정을 두고 끝남 (갈래가 거듭 죽음 등) - `revive` 가 다시 띄운다
END_STOP = "stop"                # 안전 중지 - 세부는 누가 (`<어디서> <사용자>@<장비>`, `STOP_*`)
END_LOCK_LOST = "lock_lost"      # 다른 실행 · 장비가 잠금을 가져가 스스로 물러남
END_ERROR = "error"              # 실행째 예외 - 세부는 코드 · 자리 · 예외 글
END_KILLED = "killed"            # 끝을 적지 못하고 끊김 - 다음 실행이 시작하며 적는다 (`close_dead_runs`)

# 누가 멈췄나 (`scan_lock.request_stop(by=)`).
STOP_GUI = "gui"                 # 창의 안전 중지 단추
STOP_TERMINAL = "terminal"       # `smvwp_cli.py scan --stop`
STOP_CLOSED = "closed"           # 스캔을 돌리던 창을 닫음
STOP_SETUP_CRON = "setup_cron"   # 새 판으로 다시 띄우려고
STOP_LOADTEST = "loadtest"       # 부하 시험이 자리를 비켜 달라고
STOP_PICK = "pick"               # 창에서 고른 계정을 먼저 재려고 (낮 스캔)


def close_dead_runs(conn: sqlite3.Connection, live_run_id: str = "") -> int:
    """끝을 적지 못하고 끊긴 실행을 마감한다 - 잠금을 쥔 실행이 시작할 때 (다른 실행이 살아 있을 수 없다).

    예전에는 `running` 인 채로 영영 남아 '최근 7밤에 한 일' 이 몇 밤 전 것을 '도는 중' 이라 했다. 끝 시각은 마지막
    흔적(부하 표본 · 계정의 시작과 끝)이라 몇 분 어림이다."""

    dead = conn.execute("SELECT run_id, started_at FROM scan_runs WHERE ended_at IS NULL AND status = 'running' "
                        "AND run_id != ?", (live_run_id,)).fetchall()
    for run_id, started_at in dead:
        conn.execute("UPDATE scan_runs SET ended_at = ?, status = 'error', end_note = COALESCE(end_note, ?) "
                     "WHERE run_id = ?", (last_sign(conn, run_id) or started_at, END_KILLED, run_id))
    if dead:
        conn.commit()
    return len(dead)


def last_sign(conn: sqlite3.Connection, run_id: str) -> Optional[str]:
    """그 실행이 마지막으로 무언가를 남긴 때 (부하 표본 · 계정의 시작 · 끝). 없으면 None."""

    row = conn.execute(
        "SELECT MAX(at) FROM (SELECT MAX(sampled_at) AS at FROM scan_load_samples WHERE run_id = ? "
        "UNION ALL SELECT MAX(started_at) FROM scan_run_accounts WHERE run_id = ? "
        "UNION ALL SELECT MAX(ended_at) FROM scan_run_accounts WHERE run_id = ?)",
        (run_id, run_id, run_id)).fetchone()
    return row[0] if row else None


def record_picked(conn: sqlite3.Connection, run_id: str, count: int) -> None:
    """사람이 계정을 골라 돌린 실행이다 (`run_nightly_scan(only=)`)."""

    conn.execute("UPDATE scan_runs SET picked = ? WHERE run_id = ?", (int(count), run_id))
    conn.commit()


def finish_run(conn: sqlite3.Connection, run_id: str, status: str, load=None, note: Optional[str] = None) -> None:
    """실행을 마감한다. `load`(loadstat.Summary)를 주면 CPU 점유도, `note` 를 주면 왜 끝났는지도 (`END_*`) 남긴다.

    점유율을 기록해 두는 이유: 상세 스캔이 얼마나 무거운 작업인지는 계정 크기·
    파일 수·파일시스템에 따라 달라서 **미리 예측할 수 없다.** 대신 실제로 돈
    기록이 쌓이면 "이 환경에서는 이 정도"라고 말할 수 있게 된다."""

    if note:
        conn.execute("UPDATE scan_runs SET end_note = ? WHERE run_id = ?", (note, run_id))
    if load is None or not load.samples:
        conn.execute(
            "UPDATE scan_runs SET ended_at = ?, status = ? WHERE run_id = ?",
            (utc_now_iso(), status, run_id),
        )
    else:
        conn.execute(
            "UPDATE scan_runs SET ended_at = ?, status = ?, "
            "cpu_system_percent_avg = ?, cpu_system_percent_peak = ?, "
            "cpu_top_percent_avg = ?, cpu_top_percent_peak = ?, "
            "load_avg_1m = ?, cpu_count = ?, "
            "rss_peak_kb = ?, memory_total_kb = ?, memory_peak_percent = ? "
            "WHERE run_id = ?",
            (
                utc_now_iso(),
                status,
                load.system_percent_avg,
                load.system_percent_peak,
                load.top_percent_avg,
                load.top_percent_peak,
                load.load_avg_1m,
                load.cpu_count,
                load.rss_peak_kb,
                load.memory_total_kb,
                load.memory_peak_percent,
                run_id,
            ),
        )
    conn.commit()


def set_current_target(
    conn: sqlite3.Connection,
    run_id: str,
    account_id: Optional[str],
    kind: Optional[str],
    path: Optional[str],
) -> None:
    """지금 훑고 있는 경로를 실행 행에 적는다 (표시 전용).

    `du` 하나가 몇 분씩 걸릴 수 있어서, 그동안 화면에 "실행 중"만 떠 있으면
    멈춘 것인지 진행 중인지 구분할 수 없다. 어디를 보고 있는지가 보이면
    그 자체로 진행의 증거가 된다."""

    conn.execute(
        "UPDATE scan_runs SET current_account_id = ?, current_kind = ?, "
        "current_path = ?, current_started_at = ? WHERE run_id = ?",
        (account_id, kind, path, utc_now_iso() if path else None, run_id),
    )
    conn.commit()


def latest_run(conn: sqlite3.Connection) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM scan_runs ORDER BY started_at DESC LIMIT 1"
    ).fetchone()


def run_by_id(conn: sqlite3.Connection, run_id: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM scan_runs WHERE run_id = ?", (run_id,)).fetchone()


# -- 리소스 시계열 ---------------------------------------------------------

def record_parallelism(
    conn: sqlite3.Connection,
    run_id: str,
    parallel_accounts: int,
    weekend_night: bool = False,
    mode: Optional[str] = None,
    threads: Optional[int] = None,
) -> None:
    """이 실행의 병렬도(갈래 · 갈래마다 스레드)와 밤 성격을 남긴다.

    시계열을 나중에 해석하려면 둘 다 필요하다. 숫자만 있으면 "동시 3개"가
    주말이라 그런 것인지 사람이 실험하려고 지정한 것인지 구분되지 않는다."""

    conn.execute(
        "UPDATE scan_runs SET parallel_accounts = ?, weekend_night = ?, mode = ?, walk_threads = ? "
        "WHERE run_id = ?",
        (int(parallel_accounts), 1 if weekend_night else 0, mode, threads, run_id),
    )
    conn.commit()


def prune_runs(conn: sqlite3.Connection, retention_days: int, now: Optional[datetime] = None) -> int:
    """보존 기간이 지난 실행 기록(`scan_runs`)을 지운다 - **가장 최근 실행 하나는 남긴다.**

    스캔이 1년 넘게 안 돌았어도 '마지막 실행' 은 상태 화면과 진단이 읽는다. 실행 중 리소스
    시계열(`scan_load_samples`)과 서버 표본은 자기 보존 기간으로 따로 지운다."""

    moment = now or datetime.now(timezone.utc)
    cutoff = (moment - timedelta(days=retention_days)).isoformat()
    cursor = conn.execute(
        "DELETE FROM scan_runs WHERE started_at < ? AND run_id NOT IN "
        "(SELECT run_id FROM scan_runs ORDER BY started_at DESC LIMIT 1)",
        (cutoff,),
    )
    # 계정마다 한 일 (`run_accounts`) 도 그 실행과 함께
    from . import run_accounts

    run_accounts.prune(conn)
    conn.commit()
    return cursor.rowcount


def last_runs(conn: sqlite3.Connection, limit: int = 5) -> List[sqlite3.Row]:
    """가장 최근 실행 몇 개 (최신순).

    `recent_runs` 와 달리 **시각으로 거르지 않는다.** 보고서는 `now` 를 인자로
    받아 과거 날짜로도 다시 만들 수 있는데, 벽시계로 거르면 그때 아무것도 안
    잡힌다. "며칠 안"이 아니라 "몇 개"가 필요한 자리에 쓴다.
    """

    return conn.execute(
        "SELECT * FROM scan_runs ORDER BY started_at DESC LIMIT ?", (limit,)
    ).fetchall()


def checkpoints_done_between(conn: sqlite3.Connection, started_at: str, ended_at: str) -> int:
    """그 사이에 재 낸 디렉터리(체크포인트) 수 - 밤마다 한 일을 보여 줄 때.

    지운 세대(`prune_old_generations`)의 것은 세지 못한다. 세대를 둘 남기므로
    최근 며칠은 빠짐없이 잡힌다."""

    row = conn.execute(
        "SELECT COUNT(*) FROM scan_checkpoints WHERE kind = 'baseline' "
        "AND status IN ('done', 'error') AND scanned_at >= ? AND scanned_at <= ?",
        (started_at, ended_at),
    ).fetchone()
    return int(row[0] or 0)


def get_meta(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM scan_meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO scan_meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


def recent_runs(conn: sqlite3.Connection, days: int = 30) -> List[sqlite3.Row]:
    """최근 N일 안에 시작한 실행들 (최신순).

    리소스 표본(`scan_load_samples`)의 보존 기간과 맞춰 쓰는 것이 전제다 -
    표본이 지워진 실행은 행만 남고 비교에 쓸 숫자가 없다."""

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    return conn.execute(
        "SELECT * FROM scan_runs WHERE started_at >= ? ORDER BY started_at DESC",
        (cutoff,),
    ).fetchall()


def save_load_samples(conn: sqlite3.Connection, run_id: str, samples) -> int:
    """`loadstat.Recorder`가 모은 표본을 한 번에 저장한다.

    한 건씩 commit하지 않고 모아서 넣는 이유: 표본 저장은 스캔의 부산물이라
    실패해도 스캔 결과를 뒤집으면 안 되고, 쓰기 횟수도 최소여야 한다
    (계정 병렬 실행 중이면 같은 DB에 쓰기 잠금을 다투게 된다)."""

    rows = []
    for sample in samples:
        # 워밍업 표본은 델타 기준점을 잡으려고 버리는 것이라 저장하지 않는다.
        if getattr(sample, "phase", "") == "warmup":
            continue
        rows.append(
            (
                run_id,
                sample.sampled_at,
                sample.phase,
                sample.elapsed_seconds,
                sample.cpu_busy_percent,
                sample.cpu_iowait_percent,
                sample.cpu_scan_top_percent,
                sample.load_avg_1m,
                sample.memory_total_kb,
                sample.memory_available_kb,
                sample.memory_used_percent,
                sample.active_accounts,
            )
        )
    if not rows:
        return 0
    conn.executemany(
        "INSERT INTO scan_load_samples ("
        "run_id, sampled_at, phase, elapsed_seconds, cpu_busy_percent, "
        "cpu_iowait_percent, cpu_scan_top_percent, load_avg_1m, "
        "memory_total_kb, memory_available_kb, memory_used_percent, active_accounts"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    return len(rows)


def load_samples(conn: sqlite3.Connection, run_id: str) -> List[sqlite3.Row]:
    """한 실행의 리소스 표본 (시간순)."""

    return conn.execute(
        "SELECT * FROM scan_load_samples WHERE run_id = ? ORDER BY sampled_at",
        (run_id,),
    ).fetchall()


def prune_load_samples(conn: sqlite3.Connection, retention_days: int) -> int:
    """보존 기간이 지난 리소스 표본을 지운다 (자체 비대화 방지)."""

    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    cursor = conn.execute("DELETE FROM scan_load_samples WHERE sampled_at < ?", (cutoff,))
    conn.commit()
    return cursor.rowcount
