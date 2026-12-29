"""과제 run 폴더마다 그 아래 합계와 지난 스캔 대비 (`run_folders`).

## 왜

큰 파일·큰 폴더 표는 "파일 하나가 크다" 와 "바로 든 파일이 많다" 만 잡는다. 작업 계정에게
"이 run 좀 지워 달라" 고 말하는 단위는 run 폴더(`*_run_*`)인데, 그 아래 합계는 트리를
펼쳐 하나씩 봐야 했고, 지난 스캔 대비 **어느 run 에서** 늘었는지는 볼 길이 없었다.

순회는 run 을 어느 깊이에 있든 남긴다 (`walker._keep_chain`) - 그 줄의 크기가 곧 run 아래
합계다. 그래서 새로 재지 않고 세대의 줄에서 고른다.

## run 은

이름에 `_run_` 이 있고, 계정 루트에서 거기까지 사이에 run 이 없는 폴더 (walker 의
`_is_task_run` 과 같다). run 안의 run 은 따로 세지 않는다 - 같은 바이트가 두 번 든다.
run 이 나오는 깊이도, 과제명 자리도 계정마다 다르니 가정하지 않는다.

## 새 run, 지워진 run - 아는 것만 말한다

`baseline_results` 의 줄은 "있는 것" 이 아니라 "그 세대가 걸어 들어간 곳" 이다. 그래서

- 지난 세대에 없던 run 은 지난 세대가 그 자리를 **열어 봤을 때만** '새 run' 이다 (`surely_absent`).
  아니면 '모름'. 걸어 들어간 곳은 밤마다 다르다 - 시간 초과로 쪼개지면 그 밤만 더 깊이 적힌다.
  보고서의 '과제 생성' 도 같은 규칙이다 (`new_runs`).
- 지난 세대에만 있던 run 은 이번 세대가 그 자리를 열어 봤을 때만 '지워짐' 이다.
- 어느 쪽이든 그 세대가 못 잰 체크포인트(권한·오류) 아래면 말하지 않는다 - '지웠다' 를
  잘못 말하면 정리를 부탁한 사람이 헛걸음을 하고, '새로 생겼다' 를 잘못 말하면 엉뚱한
  사람에게 묻는다.

`account_id, generation, path` 가 기본 키라 "그 폴더 아래 줄이 하나라도 있나" 는 경로
범위 하나로 끝난다 (`path > 'a/b/' AND path < 'a/b0'` - `/` 다음 글자가 `0`).

## 계정 합계에 든 run 만 센다

계정 잰 합계는 측정 단위(깊이 0 줄 - 체크포인트 루트, 끊긴 잼이면 끝난 바로 아래 폴더)의
합이다 (`measured_total_kb`). run 은 그 단위 하나 안에 있어야 그 합에 든다. 큰 폴더가 시간
초과로 끊기면 못 끝난 아래 폴더 **안의** 끝난 run 줄이 먼저 남는데,

- 그 아래 폴더를 다시 잴 때 run 이 지워졌거나 이름이 바뀌었으면 옛 줄이 남는다 - 다시 잰
  단위보다 **먼저** 남긴 줄이다 (`stale`).
- 그 아래 폴더를 못 쟀으면(오류) 그 run 을 감싼 단위가 없다 (`outside`).

어느 쪽이든 run 합계에만 들어 '잰 용량의 120%' 가 됐다 (2026-12-08 실기). 이제 스캔이 다시
잴 때 옛 줄을 지우지만(`drop_rows_under`) 그 전에 남은 줄도 있어 읽을 때도 가린다.
"""

from __future__ import annotations

import sqlite3
from typing import Dict, Iterable, List, Optional

from .. import snapshots, workflow
from . import laps
from .results import unit_rows

# 줄의 '견줌' 칸.
RUN_NOTE_COMPARED = ""        # 두 세대 모두에 있다 - prev 가 지난 크기
RUN_NOTE_NEW = "new"          # 지난 세대가 그 자리를 열어 봤는데 없었다
RUN_NOTE_GONE = "gone"        # 이번 세대가 그 자리를 열어 봤는데 없었다 (kb 0)
RUN_NOTE_UNKNOWN = "unknown"  # 지난 세대에 없지만 그 자리를 안 열어 봤다 - 모른다

# 요약에 싣는 줄 수. 창이 30초마다 읽는 파일(`scan_view`)에 계정마다 들어가므로 끝없이
# 늘리지 않는다 - 큰 것 `BY_SIZE` 개와, 그 밖에서 변화가 큰 것 `BY_CHANGE` 개.
BY_SIZE = 400
BY_CHANGE = 100

_COLUMNS = "path, size_kb, file_count, newest_mtime, cold_kb, completed_at"


def is_task_run(path: str, account_path: str = "") -> bool:
    """`path` 가 과제 run 폴더인가 - 이름에 `_run_`, 계정 루트에서 거기까지 run 이 없다.

    `account_path` 를 모르면 경로 전체의 성분으로 본다 (계정 경로에 `_run_` 이 들면 틀린다).
    스냅샷 폴더(`.snapshot*`) 안의 것은 run 이 아니다 - 과거 시점의 사본이라 세면 같은 run 을
    두 번 센다. 이제는 재지도 않지만, 예전 규칙으로 깊은 자리에서 잰 줄이 남아 있다
    (`smvwp.snapshots`)."""

    normalized = (path or "").rstrip("/")
    if account_path:
        parts = workflow.relative_parts(normalized, account_path)
    else:
        parts = [part for part in normalized.split("/") if part]
    if not parts or not workflow.is_run_dir(parts[-1]):
        return False
    if any(snapshots.is_snapshot_dir(part) for part in parts):
        return False
    return not any(workflow.is_run_dir(part) for part in parts[:-1])


def _units(conn, account_id: str, generation: int) -> Dict[str, Optional[str]]:
    """그 세대의 측정 단위 `{경로: 잰 때}` - 계정 합계가 더하는 줄 (`measured_total_kb`)."""

    return {row["path"].rstrip("/"): row["completed_at"]
            for row in unit_rows(conn, account_id, generation, "path, completed_at")}


def _unit_of(path: str, units: Dict[str, Optional[str]], account_path: str) -> Optional[str]:
    """`path` 를 감싼 측정 단위 (자신 또는 조상). 없으면 None - 계정 루트 위로는 안 간다."""

    root = (account_path or "").rstrip("/")
    current = path
    while current:
        if current in units:
            return current
        if (root and current == root) or "/" not in current:
            return None
        current = current.rsplit("/", 1)[0]
    return None


def _run_rows(conn, account_id: str, generation: int, account_path: str,
              left_out: Optional[dict] = None) -> Dict[str, sqlite3.Row]:
    """그 세대의 과제 run 줄 `{경로: 줄}`. 경로만 훑어 run 을 찾고 (인덱스만 읽는다) 그 줄만 가져온다.

    계정 합계에 안 드는 줄은 빼고 `left_out` 에 센다 - 감싼 단위가 없으면 `outside`, 감싼
    단위를 그 줄보다 나중에 다시 쟀으면(그때 없었다) `stale`."""

    paths = []
    inside = None        # 방금 찾은 run 의 안 - 거기에는 셀 것이 없다
    for (path,) in laps.every(conn, account_id, generation, "path"):
        if not (inside and path.startswith(inside)) and is_task_run(path, account_path):
            paths.append(path)
            inside = path + "/"
    found = laps.at(conn, account_id, generation, paths, _COLUMNS)
    if not found:
        return found
    units = _units(conn, account_id, generation)
    if not units:
        return found   # 측정 단위를 모르는 옛 DB - 가릴 근거가 없다
    kept: Dict[str, sqlite3.Row] = {}
    for path, row in found.items():
        unit = _unit_of(path, units, account_path)
        if unit is None:
            why = "outside"
        else:
            unit_at, row_at = units[unit], row["completed_at"]
            why = "stale" if (unit_at and row_at and row_at < unit_at) else ""
        if not why:
            kept[path] = row
        elif left_out is not None:
            left_out[why] += 1
            left_out[why + "_kb"] += row["size_kb"] or 0
    return kept


def _recorded(conn, account_id: str, generation: int, path: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM baseline_results WHERE account_id = ? AND generation = ? AND path = ?",
        (account_id, generation, path),
    ).fetchone() is not None


def _under_any(path: str, roots: Iterable[str]) -> bool:
    return any(path == root or path.startswith(root + "/") for root in roots)


def _unseen_roots(conn, account_id: str, generation: int) -> List[str]:
    """그 세대가 아예 못 잰 체크포인트들 - 그 아래는 있었는지 없었는지 모른다."""

    return [
        row["path"].rstrip("/") for row in conn.execute(
            "SELECT path FROM scan_checkpoints WHERE account_id = ? AND kind = 'baseline' "
            "AND generation = ? AND status = 'error'",
            (account_id, generation),
        )
    ]


def surely_absent(conn, account_id: str, generation: int, path: str,
                  account_path: str = "", unseen: Iterable[str] = ()) -> bool:
    """`generation` 이 그 자리를 열어 봤는데 `path` 가 없었나.

    위로 올라가며 그 세대가 안을 열어 본 첫 폴더를 찾는다. 그 폴더 바로 아래의 (이 경로
    쪽) 자식이 기록에 없으면 없었던 것이 맞고, 있었으면(기록은 있지만 안은 안 열었다)
    모른다. 나눠 잰 폴더는 자기 줄 없이 안만 적혀 있다 - 그것도 있었던 것이다. 계정 루트 위로는
    가지 않는다."""

    if _under_any(path, unseen):
        return False
    root = (account_path or "").rstrip("/")
    current = path.rstrip("/")
    while "/" in current:
        parent = current.rsplit("/", 1)[0]
        if not parent or (root and parent != root and not parent.startswith(root + "/")):
            return False
        if laps.opened(conn, account_id, generation, parent):
            return not (_recorded(conn, account_id, generation, current)
                        or laps.opened(conn, account_id, generation, current))
        current = parent
    return False


def _row(path: str, row, kb: int, prev: Optional[int], note: str) -> dict:
    return {
        "path": path, "kb": kb, "prev": prev, "note": note,
        "files": row["file_count"], "newest": row["newest_mtime"], "cold": row["cold_kb"],
    }


def run_change(row: dict) -> Optional[int]:
    """그 run 의 지난 스캔 대비 증감 (KB). 모르면 None."""

    if row["note"] == RUN_NOTE_NEW:
        return row["kb"]
    if row["note"] == RUN_NOTE_GONE:
        return -(row["prev"] or 0)
    if row["prev"] is None:
        return None
    return row["kb"] - row["prev"]


def new_runs(conn, account_id: str, generation: Optional[int], previous_generation: Optional[int],
             account_path: str = "") -> "tuple[List[sqlite3.Row], int]":
    """지난 세대에 없던 과제 run - `([줄, ...], 모르는 수)`. 보고서의 '과제 생성'.

    견줄 세대가 없으면(첫 스캔) 빈 것이다 - 전부 '새 과제' 라 하면 보고서가 수천 줄로 덮인다. 모르는 수는
    보고서가 밝힌다: 그것이 많으면 스캔 범위가 밤마다 흔들린다는 뜻이다."""

    if not generation or not laps.exists(conn, account_id, previous_generation):
        return [], 0
    current = _run_rows(conn, account_id, generation, account_path)
    known = laps.at(conn, account_id, previous_generation, current, "path")
    unseen = _unseen_roots(conn, account_id, previous_generation)
    rest = [path for path in current if path not in known]
    found = [current[path] for path in rest
             if surely_absent(conn, account_id, previous_generation, path, account_path, unseen)]
    return found, len(rest) - len(found)


def run_folders(conn, account_id: str, generation: Optional[int],
                previous_generation: Optional[int], account_path: str = "") -> dict:
    """과제 run 폴더들 `{rows, count, kb, compared, new, gone, change_kb}`.

    - `rows`: `[{path, kb, prev, note, files, newest, cold}]` 큰 것부터 (`BY_SIZE` + `BY_CHANGE`
      개까지). `files`·`newest`·`cold` 는 그 아래 전부의 파일 수·가장 새 파일의 때·오래 안
      바뀐 양 - 순회가 남기지 않은 스캔(`du` 엔진)이면 None.
    - `count`·`kb`: 이번 세대의 run 전부 (줄을 자르기 전).
    - `compared`: 지난 세대가 있어 견줬나. 아니면 `new`·`gone`·`change_kb` 는 0 이다.
    - `change_kb`: 아는 증감의 합 (두 세대 모두 있는 run + 새 run - 지워진 run).
    - `outside`·`outside_kb`·`stale`·`stale_kb`: 계정 합계에 안 들어 뺀 이번 세대 run 줄
      (위 '계정 합계에 든 run 만 센다')."""

    left_out = {"outside": 0, "outside_kb": 0, "stale": 0, "stale_kb": 0}
    empty = {"rows": [], "count": 0, "kb": 0, "compared": False, "new": 0, "gone": 0,
             "change_kb": 0, **left_out}
    if not generation:
        return empty
    current = _run_rows(conn, account_id, generation, account_path, left_out)
    previous: Dict[str, sqlite3.Row] = {}
    compared = False
    if previous_generation:
        previous = _run_rows(conn, account_id, previous_generation, account_path)
        compared = bool(previous) or laps.exists(conn, account_id, previous_generation)

    rows: List[dict] = []
    unseen_before = _unseen_roots(conn, account_id, previous_generation) if compared else []
    for path, row in current.items():
        kb = row["size_kb"] or 0
        if not compared:
            rows.append(_row(path, row, kb, None, RUN_NOTE_UNKNOWN))
        elif path in previous:
            rows.append(_row(path, row, kb, previous[path]["size_kb"] or 0, RUN_NOTE_COMPARED))
        elif surely_absent(conn, account_id, previous_generation, path, account_path,
                           unseen_before):
            rows.append(_row(path, row, kb, None, RUN_NOTE_NEW))
        else:
            rows.append(_row(path, row, kb, None, RUN_NOTE_UNKNOWN))
    if compared:
        unseen_now = _unseen_roots(conn, account_id, generation)
        for path, row in previous.items():
            if path not in current and surely_absent(conn, account_id, generation, path,
                                                     account_path, unseen_now):
                rows.append(_row(path, row, 0, row["size_kb"] or 0, RUN_NOTE_GONE))

    changes = [run_change(row) for row in rows]
    summary = {
        "count": len(current),
        "kb": sum(row["kb"] for row in rows),
        "compared": compared,
        "new": sum(1 for row in rows if row["note"] == RUN_NOTE_NEW),
        "gone": sum(1 for row in rows if row["note"] == RUN_NOTE_GONE),
        "change_kb": sum(change for change in changes if change is not None),
        **left_out,
    }
    by_size = sorted(rows, key=lambda row: (-row["kb"], row["path"]))
    kept = by_size[:BY_SIZE]
    chosen = {row["path"] for row in kept}
    moved = sorted(
        (row for row in by_size[BY_SIZE:] if run_change(row)),
        key=lambda row: (-abs(run_change(row)), row["path"]),
    )
    for row in moved[:BY_CHANGE]:
        if row["path"] not in chosen:
            kept.append(row)
    kept.sort(key=lambda row: (-row["kb"], -(row["prev"] or 0), row["path"]))
    return {"rows": kept, **summary}
