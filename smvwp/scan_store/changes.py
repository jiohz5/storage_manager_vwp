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

이 판 전에 끝난 바퀴도 채운다 (`backfill`, 계정마다 한 번 - 업데이트 뒤 준비 · 다음 스캔 시작, 사용자
"기존 데이터로 못 하나, 꼭 하룻밤 지나야 되나"): 결과 표에 남은 마지막 두 바퀴는 위와 같이 모든 깊이,
그 앞은 폴더 이력(계정 바로 아래 폴더, 바퀴마다)으로 맨 위 폴더만 (`NOTE_TOP`).
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from . import laps
from .results import generation_completed_at

KIND_FOLDER = "folder"
KIND_FILE = "file"
KIND_DIR = "dir"
KINDS = (KIND_FOLDER, KIND_FILE, KIND_DIR)

NOTE_NEW = "new"            # 새 폴더 - 전 0
NOTE_GONE = "gone"          # 없어진 폴더 - 지금 0
NOTE_UNLISTED = "unlisted"  # 지난 상위 목록에 없던 파일 · 폴더 - 전을 모른다
NOTE_TOP = "top"            # 이 판 전 바퀴 - 폴더 이력이라 계정 바로 아래 폴더만 안다 (`backfill`)

# 계정마다 지난 기록으로 채웠다는 표 (`scan_meta`, 값은 채운 때)
FILLED_KEY = "size_changes_filled"
# 언제부터 견줘 봤나 (`scan_meta`) - 채운 것은 바뀐 곳만 줄로 남아, 가장 이른 줄로는 '그 앞은 안 봤다'
# 와 '봤는데 바뀐 것이 없다' 를 가르지 못한다.
SINCE_KEY = "size_changes_since"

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
    return row[0] if row and row[0] else generation_completed_at(conn, account_id, previous)


def _needed(conn, account_id: str, generations: Tuple[int, int], min_kb: int) -> List[Dict[str, Tuple[int, int]]]:
    """`folder_changes` 의 답을 정하는 줄만 두 바퀴에서 - 바퀴를 통째로 읽지 않는다. 다 넣은 것과 같은 답이다.

    말할 것은 어느 한쪽이 `min_kb` 이상인 폴더뿐이다. 그 폴더마다 두 바퀴의 줄과, 한쪽에 없으면 거기서 그 부모의
    줄과 그 안에 적힌 줄 하나 (없었나, 나눠 쟀나). 그리고 그 바퀴에서 가장 깊은 줄 하나."""

    def plain(rows) -> Dict[str, Tuple[int, int]]:
        return {row["path"]: (row["size_kb"] or 0, row["depth"] or 0) for row in rows}

    laps_read = [plain(laps.big(conn, account_id, generation, min_kb, "path, size_kb, depth"))
                 for generation in generations]
    wanted = set().union(*laps_read)
    for generation, rows in zip(generations, laps_read):
        missing = wanted - set(rows)
        rows.update(plain(laps.at(conn, account_id, generation, missing | {_up(path) for path in missing},
                                  "path, size_kb, depth").values()))
        rows.update(plain(laps.deepest(conn, account_id, generation, "path, size_kb, depth")))
        for path in missing - set(rows):
            rows.update(plain(laps.inside(conn, account_id, generation, path, "path, size_kb, depth", _SEPS)))
    return laps_read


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

    since, rows = _pass_rows(conn, account_id, generation, at, account_path, previous, min_kb)
    conn.executemany(
        "INSERT OR REPLACE INTO size_changes "
        "(account_id, kind, path, at, since, before_kb, after_kb, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(account_id, kind, path, at, since, before, after, note)
         for kind, path, before, after, note in rows],
    )
    conn.commit()
    return len(rows)


def _pass_rows(conn, account_id: str, generation: int, at: str, account_path: str,
               previous: Optional[int], min_kb: int) -> "tuple[Optional[str], List[tuple]]":
    """`(앞 바퀴 끝낸 때, [(종류, 경로, 전, 지금, 쪽지), ...])` - 크게 바뀐 것부터 `MAX_PER_PASS` 까지."""

    if previous is None:
        previous = previous_generation(conn, account_id, generation)
    if previous is None:
        return None, []
    current_sizes, previous_sizes = _needed(conn, account_id, (generation, previous), min_kb)
    if not current_sizes or not previous_sizes:
        return None, []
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
    return since, rows[:MAX_PER_PASS]


def history_changes(points: Dict[str, List[tuple]], since: str, min_kb: int = MIN_KB) -> List[tuple]:
    """폴더 이력 `{폴더: [(끝낸 때, KB), ...]}` (오래된 것부터) -> `[(폴더, 끝낸 때, 앞 끝, 전, 지금), ...]`.

    폴더마다 잇단 두 점 사이 `min_kb` 넘게 바뀐 것, 끝낸 때가 `since` 뒤인 것만. 한쪽에만 있는
    폴더는 말하지 않는다 - 이력은 못 잰 체크포인트가 든 폴더를 그 바퀴에서 빼 두어, 없다고 새것 ·
    없어진 것이라 할 수 없다."""

    out = []
    for path, rows in points.items():
        for (before_at, before), (at, after) in zip(rows, rows[1:]):
            if at >= since and abs((after or 0) - (before or 0)) >= min_kb:
                out.append((path, at, before_at, before or 0, after or 0))
    return out


def backfill(conn: sqlite3.Connection, accounts, now: Optional[datetime] = None,
             min_kb: int = MIN_KB, keep_days: int = KEEP_DAYS) -> int:
    """이 판 전에 끝난 바퀴도 - 계정마다 한 번 (`FILLED_KEY`). 새로 넣은 줄 수.

    결과 표에 남은 마지막 두 바퀴는 `record` 와 같이 (모든 깊이 · 큰 파일 · 파일 많은 폴더), 그 앞
    `keep_days` 안은 폴더 이력의 맨 위 폴더만 (`NOTE_TOP`). 이미 남은 줄(이 판이 바퀴 끝에 남긴 것)은
    그대로 둔다 - 같은 바퀴의 같은 곳이면 깊은 쪽을 먼저 넣어 그것이 남는다."""

    from . import runs

    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=keep_days)).isoformat()
    added = 0
    covered: Optional[str] = None
    for account in accounts:
        key = f"{FILLED_KEY}:{account.account_id}"
        if runs.get_meta(conn, key):
            continue
        rows: List[tuple] = []
        state = conn.execute(
            "SELECT last_completed_generation, last_baseline_completed_at FROM account_scan_state "
            "WHERE account_id = ?", (account.account_id,),
        ).fetchone()
        if state and state[0] is not None and state[1] and state[1] >= cutoff:
            since, found = _pass_rows(conn, account.account_id, int(state[0]), state[1], account.path,
                                      None, min_kb)
            rows += [(account.account_id, kind, path, state[1], since, before, after, note)
                     for kind, path, before, after, note in found]
        points: Dict[str, List[tuple]] = {}
        for row in conn.execute(
            "SELECT path, completed_at, size_kb FROM folder_history WHERE account_id = ? "
            "ORDER BY path, completed_at", (account.account_id,),
        ):
            points.setdefault(row[0], []).append((row[1], row[2]))
        stamps = [at for rows_of in points.values() for at, _size in rows_of]
        if stamps:
            start = max(cutoff, min(stamps))
            covered = start if covered is None else min(covered, start)
        rows += [(account.account_id, KIND_FOLDER, path, at, since, before, after, NOTE_TOP)
                 for path, at, since, before, after in history_changes(points, cutoff, min_kb)]
        before_count = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO size_changes "
            "(account_id, kind, path, at, since, before_kb, after_kb, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        added += conn.total_changes - before_count
        runs.set_meta(conn, key, now.isoformat())   # 넣은 줄과 함께 commit
    known = runs.get_meta(conn, SINCE_KEY)
    if covered is not None and (not known or covered < known):
        runs.set_meta(conn, SINCE_KEY, covered)
    return added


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
    """언제부터 견줘 봤나 - 그 앞은 모른다. 지난 기록으로 채웠으면(`SINCE_KEY`) 그때, 아니면 처음
    남긴 줄 (판 2026.12.16.4 부터 바퀴 끝에)."""

    from . import runs

    row = conn.execute("SELECT MIN(at) FROM size_changes").fetchone()
    found = [value for value in (runs.get_meta(conn, SINCE_KEY), row[0] if row else None) if value]
    return min(found) if found else None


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
