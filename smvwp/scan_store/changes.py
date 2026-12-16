"""바퀴마다 크기가 크게 바뀐 곳 (`size_changes`) - 상세 스캔 '최근 늘어난 곳' (2026-12-16).

사용자 "며칠 새에 늘어난 용량을 추적하고 싶은데, 최근 용량 증가 요인을 1일 · 1주 · 1달 정도로
추려서 큰 파일이건 큰 폴더건 변화를 준 항목을 따로 보게". 결과 표(`baseline_results`)와 큰 파일 ·
파일 많은 폴더 목록은 두 바퀴만 남는다 (`prune_old_generations`) - 바로 앞 바퀴와만 견줄 수 있었다.

바퀴를 끝낼 때(`nightly_scan.finish_generation`) 바로 앞 바퀴와 견줘 `MIN_KB`(1GB) 넘게 바뀐 것만
한 줄씩 남긴다 (`KEEP_DAYS` 40일, 한 바퀴 `MAX_PER_PASS` 줄까지 - 크게 바뀐 것부터):

- 폴더 (`KIND_FOLDER`): 결과 표의 모든 깊이. 두 바퀴 모두 잰 폴더는 전 · 지금, 새 폴더는 전 0
  (`NOTE_NEW`), 없어진 폴더는 지금 0 (`NOTE_GONE`). 부모 폴더의 안을 그 바퀴가 적었을 때만 새것 ·
  없어진 것이라 한다 (깊이 끝 폴더의 안은 모른다). 못 잰 체크포인트 아래와 한쪽에서 나눠 잰 폴더는
  건너뛴다. 부모와 자식이 함께 남는다 - 화면이 '누가 늘렸나' 로 접는다 (`recent_growth`).
- 큰 파일 (`KIND_FILE`) · 파일 많은 폴더 (`KIND_DIR`): 상위 목록끼리. 둘 다 있으면 전 · 지금, 지난
  목록에 없었으면 전을 모른다 (`NOTE_UNLISTED` - 새 파일이거나 그때는 작았다). 목록에서 빠진 것은
  남기지 않는다 (지웠는지 작아졌는지 모른다). 파일 많은 폴더는 같은 폴더가 폴더 줄에 있으면 뺀다.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

KIND_FOLDER = "folder"
KIND_FILE = "file"
KIND_DIR = "dir"
KINDS = (KIND_FOLDER, KIND_FILE, KIND_DIR)

NOTE_NEW = "new"            # 새 폴더 - 전 0
NOTE_GONE = "gone"          # 없어진 폴더 - 지금 0
NOTE_UNLISTED = "unlisted"  # 지난 상위 목록에 없던 파일 · 폴더 - 전을 모른다

MIN_KB = 1024 * 1024        # 1GB 넘게 바뀐 것만
KEEP_DAYS = 40
MAX_PER_PASS = 2000


@dataclass(frozen=True)
class Change:
    account_id: str
    kind: str
    path: str
    at: str                      # 이 바퀴를 끝낸 때 (UTC ISO)
    since: Optional[str]         # 견준 앞 바퀴를 끝낸 때
    before_kb: Optional[int]     # None - 모른다 (`NOTE_UNLISTED`)
    after_kb: Optional[int]
    note: Optional[str] = None

    @property
    def delta_kb(self) -> int:
        return (self.after_kb or 0) - (self.before_kb or 0)


_SEPS = "/\\" if os.name == "nt" else "/"


def _up(node: str) -> str:
    """부모 경로. 구분자가 없으면 빈 것 - 위로 걷는 고리가 늘 끝난다 (구분자 없는 경로에서
    `rsplit` 이 그대로 돌려주어 시험이 멈췄다, 2026-12-16)."""

    cut = max(node.rfind(sep) for sep in _SEPS)
    return node[:cut] if cut > 0 else ""


def _unmeasured(path: str, root: str, bad: set) -> bool:
    node = path
    while len(node) > len(root):
        if node in bad:
            return True
        node = _up(node)
    return False


def _inside(rows: Dict[str, tuple], root: str) -> set:
    """기록된 경로의 조상 전부 (계정 안) - '그 안을 적었다' 또는 '나눠 쟀다'."""

    out = set()
    for path in rows:
        node = _up(path)
        while len(node) > len(root) and node not in out:
            out.add(node)
            node = _up(node)
    return out


def folder_changes(
    current: Dict[str, Tuple[int, int]],
    previous: Dict[str, Tuple[int, int]],
    account_path: str,
    current_bad: Iterable[str] = (),
    previous_bad: Iterable[str] = (),
    min_kb: int = MIN_KB,
) -> List[tuple]:
    """두 바퀴의 `{경로: (KB, 깊이)}` -> `[(경로, 전 KB, 지금 KB, 쪽지), ...]`.

    깊이는 결과 표의 것 (체크포인트 루트에서 0). 그 바퀴에서 가장 깊은 것보다 얕은 폴더는 안을
    다 적었다 - 그 아래에서만 새 폴더 · 없어진 폴더를 말한다."""

    root = account_path.rstrip("/")
    bad = {path.rstrip("/") for path in (*current_bad, *previous_bad)}
    deepest_now = max((depth for _size, depth in current.values()), default=0)
    deepest_before = max((depth for _size, depth in previous.values()), default=0)
    inside_now, inside_before = _inside(current, root), _inside(previous, root)

    def listed_inside(rows, deepest, parent) -> bool:
        if parent == root:
            return bool(rows)
        return parent in rows and rows[parent][1] < deepest

    out = []
    for path, (size, _depth) in current.items():
        if _unmeasured(path, root, bad):
            continue
        if path in previous:
            before = previous[path][0]
            if abs(size - before) >= min_kb:
                out.append((path, before, size, None))
        elif (size >= min_kb and path not in inside_before
              and listed_inside(previous, deepest_before, _up(path))):
            out.append((path, 0, size, NOTE_NEW))
    for path, (size, _depth) in previous.items():
        if path in current or size < min_kb or path in inside_now or _unmeasured(path, root, bad):
            continue
        if listed_inside(current, deepest_now, _up(path)):
            out.append((path, size, 0, NOTE_GONE))
    return out


def listed_changes(current: Dict[str, int], previous: Dict[str, int],
                   min_kb: int = MIN_KB) -> List[tuple]:
    """상위 목록 둘 -> `[(경로, 전 KB 또는 None, 지금 KB, 쪽지), ...]`. 지난 목록이 없으면 빈 것."""

    if not previous:
        return []
    out = []
    for path, size in current.items():
        before = previous.get(path)
        if before is None:
            if size >= min_kb:
                out.append((path, None, size, NOTE_UNLISTED))
        elif abs(size - before) >= min_kb:
            out.append((path, before, size, None))
    return out


def previous_generation(conn: sqlite3.Connection, account_id: str, generation: int) -> Optional[int]:
    row = conn.execute(
        "SELECT MAX(generation) FROM baseline_results WHERE account_id = ? AND generation < ?",
        (account_id, generation),
    ).fetchone()
    return row[0] if row and row[0] is not None else None


def _since(conn: sqlite3.Connection, account_id: str, at: str, previous: int) -> Optional[str]:
    """앞 바퀴를 끝낸 때 - 폴더 이력의 바로 앞 끝 (계정 합계와 같은 시계), 없으면 결과 표."""

    row = conn.execute(
        "SELECT MAX(completed_at) FROM folder_history WHERE account_id = ? AND completed_at < ?",
        (account_id, at),
    ).fetchone()
    if row and row[0]:
        return row[0]
    row = conn.execute(
        "SELECT MAX(completed_at) FROM baseline_results WHERE account_id = ? AND generation = ?",
        (account_id, previous),
    ).fetchone()
    return row[0] if row else None


def _sizes(conn, account_id: str, generation: int) -> Dict[str, Tuple[int, int]]:
    return {
        row[0].rstrip("/"): (row[1] or 0, row[2] or 0)
        for row in conn.execute(
            "SELECT path, size_kb, depth FROM baseline_results WHERE account_id = ? AND generation = ?",
            (account_id, generation),
        )
    }


def _bad(conn, account_id: str, generation: int) -> List[str]:
    return [
        row[0] for row in conn.execute(
            "SELECT path FROM scan_checkpoints WHERE account_id = ? AND kind = 'baseline' "
            "AND generation = ? AND status = 'error'",
            (account_id, generation),
        )
    ]


def _listed(conn, table: str, account_id: str, generation: int) -> Dict[str, int]:
    return {
        row[0]: row[1] or 0
        for row in conn.execute(
            f"SELECT path, size_kb FROM {table} WHERE account_id = ? AND generation = ?",
            (account_id, generation),
        )
    }


def record(conn: sqlite3.Connection, account_id: str, generation: int, at: str, account_path: str,
           previous: Optional[int] = None, min_kb: int = MIN_KB) -> int:
    """끝낸 바퀴를 바로 앞 바퀴와 견줘 크게 바뀐 것을 남긴다. 남긴 줄 수.

    앞 바퀴가 없으면(첫 바퀴) 아무것도 남기지 않는다. 옛 세대를 지우기 전에 부른다."""

    if previous is None:
        previous = previous_generation(conn, account_id, generation)
    if previous is None:
        return 0
    current_sizes, previous_sizes = _sizes(conn, account_id, generation), _sizes(conn, account_id, previous)
    if not current_sizes or not previous_sizes:
        return 0
    since = _since(conn, account_id, at, previous)
    rows = [
        (KIND_FOLDER, *found) for found in folder_changes(
            current_sizes, previous_sizes, account_path,
            _bad(conn, account_id, generation), _bad(conn, account_id, previous), min_kb)
    ]
    folders = {row[1] for row in rows}
    rows += [
        (KIND_FILE, *found) for found in listed_changes(
            _listed(conn, "baseline_large_files", account_id, generation),
            _listed(conn, "baseline_large_files", account_id, previous), min_kb)
    ]
    rows += [
        (KIND_DIR, *found) for found in listed_changes(
            _listed(conn, "baseline_large_dirs", account_id, generation),
            _listed(conn, "baseline_large_dirs", account_id, previous), min_kb)
        if found[0].rstrip("/") not in folders
    ]
    rows.sort(key=lambda row: -abs((row[3] or 0) - (row[2] or 0)))
    rows = rows[:MAX_PER_PASS]
    conn.executemany(
        "INSERT OR REPLACE INTO size_changes "
        "(account_id, kind, path, at, since, before_kb, after_kb, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(account_id, kind, path, at, since, before, after, note)
         for kind, path, before, after, note in rows],
    )
    conn.commit()
    return len(rows)


def read(conn: sqlite3.Connection, since: str) -> List[Change]:
    """`since` 뒤에 끝낸 바퀴의 줄 - 오래된 것부터."""

    return [
        Change(row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[7])
        for row in conn.execute(
            "SELECT account_id, kind, path, at, since, before_kb, after_kb, note FROM size_changes "
            "WHERE at >= ? ORDER BY at, account_id, kind, path",
            (since,),
        )
    ]


def first_at(conn: sqlite3.Connection) -> Optional[str]:
    """처음 남긴 때 - 그 앞은 모은 적이 없다 (판 2026.12.16.4 부터)."""

    row = conn.execute("SELECT MIN(at) FROM size_changes").fetchone()
    return row[0] if row else None


def pass_totals(conn: sqlite3.Connection, since: str) -> Dict[str, List[tuple]]:
    """계정마다 바퀴를 끝낸 때의 잰 합 `[(끝낸 때, KB), ...]` (폴더 이력, 오래된 것부터)."""

    out: Dict[str, List[tuple]] = {}
    for row in conn.execute(
        "SELECT account_id, completed_at, SUM(size_kb) FROM folder_history WHERE completed_at >= ? "
        "GROUP BY account_id, completed_at ORDER BY account_id, completed_at",
        (since,),
    ):
        out.setdefault(row[0], []).append((row[1], row[2] or 0))
    return out


def prune(conn: sqlite3.Connection, keep_days: int = KEEP_DAYS, now: Optional[datetime] = None) -> int:
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=keep_days)).isoformat()
    cursor = conn.execute("DELETE FROM size_changes WHERE at < ?", (cutoff,))
    conn.commit()
    return cursor.rowcount
