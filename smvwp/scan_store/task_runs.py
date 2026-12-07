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

- 지난 세대에 없던 run 은 지난 세대가 그 자리를 **열어 봤을 때만** '새 run' 이다
  (`is_confidently_new` 와 같은 규칙을 줄 단위 조회로). 아니면 '모름'.
- 지난 세대에만 있던 run 은 이번 세대가 그 자리를 열어 봤을 때만 '지워짐' 이다.
- 어느 쪽이든 그 세대가 못 잰 체크포인트(권한·오류) 아래면 말하지 않는다 - '지웠다' 를
  잘못 말하면 정리를 부탁한 사람이 헛걸음을 하고, '새로 생겼다' 를 잘못 말하면 엉뚱한
  사람에게 묻는다.

`account_id, generation, path` 가 기본 키라 "그 폴더 아래 줄이 하나라도 있나" 는 경로
범위 하나로 끝난다 (`path > 'a/b/' AND path < 'a/b0'` - `/` 다음 글자가 `0`).
"""

from __future__ import annotations

import sqlite3
from typing import Dict, Iterable, List, Optional

from .. import snapshots, workflow

# 줄의 '견줌' 칸.
RUN_NOTE_COMPARED = ""        # 두 세대 모두에 있다 - prev 가 지난 크기
RUN_NOTE_NEW = "new"          # 지난 세대가 그 자리를 열어 봤는데 없었다
RUN_NOTE_GONE = "gone"        # 이번 세대가 그 자리를 열어 봤는데 없었다 (kb 0)
RUN_NOTE_UNKNOWN = "unknown"  # 지난 세대에 없지만 그 자리를 안 열어 봤다 - 모른다

# 요약에 싣는 줄 수. 창이 30초마다 읽는 파일(`scan_view`)에 계정마다 들어가므로 끝없이
# 늘리지 않는다 - 큰 것 `BY_SIZE` 개와, 그 밖에서 변화가 큰 것 `BY_CHANGE` 개.
BY_SIZE = 400
BY_CHANGE = 100

_COLUMNS = "path, size_kb, file_count, newest_mtime, cold_kb"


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


def _run_rows(conn, account_id: str, generation: int, account_path: str) -> Dict[str, sqlite3.Row]:
    """그 세대의 과제 run 줄 `{경로: 줄}`. `_` 는 LIKE 의 한 글자라 ESCAPE 와 함께."""

    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM baseline_results "
        "WHERE account_id = ? AND generation = ? AND path LIKE ? ESCAPE '\\'",
        (account_id, generation, "%\\_run\\_%"),
    ).fetchall()
    return {
        row["path"].rstrip("/"): row for row in rows
        if is_task_run(row["path"], account_path)
    }


def _opened(conn, account_id: str, generation: int, folder: str) -> bool:
    """그 세대가 이 폴더 안의 줄을 하나라도 남겼나 = 안을 열어 봤나."""

    prefix = folder.rstrip("/") + "/"
    return conn.execute(
        "SELECT 1 FROM baseline_results WHERE account_id = ? AND generation = ? "
        "AND path > ? AND path < ? LIMIT 1",
        (account_id, generation, prefix, prefix[:-1] + "0"),
    ).fetchone() is not None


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
    모른다. 계정 루트 위로는 가지 않는다."""

    if _under_any(path, unseen):
        return False
    root = (account_path or "").rstrip("/")
    current = path.rstrip("/")
    while "/" in current:
        parent = current.rsplit("/", 1)[0]
        if not parent or (root and parent != root and not parent.startswith(root + "/")):
            return False
        if _opened(conn, account_id, generation, parent):
            return not _recorded(conn, account_id, generation, current)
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


def run_folders(conn, account_id: str, generation: Optional[int],
                previous_generation: Optional[int], account_path: str = "") -> dict:
    """과제 run 폴더들 `{rows, count, kb, compared, new, gone, change_kb}`.

    - `rows`: `[{path, kb, prev, note, files, newest, cold}]` 큰 것부터 (`BY_SIZE` + `BY_CHANGE`
      개까지). `files`·`newest`·`cold` 는 그 아래 전부의 파일 수·가장 새 파일의 때·오래 안
      바뀐 양 - 순회가 남기지 않은 스캔(`du` 엔진)이면 None.
    - `count`·`kb`: 이번 세대의 run 전부 (줄을 자르기 전).
    - `compared`: 지난 세대가 있어 견줬나. 아니면 `new`·`gone`·`change_kb` 는 0 이다.
    - `change_kb`: 아는 증감의 합 (두 세대 모두 있는 run + 새 run - 지워진 run)."""

    empty = {"rows": [], "count": 0, "kb": 0, "compared": False, "new": 0, "gone": 0,
             "change_kb": 0}
    if not generation:
        return empty
    current = _run_rows(conn, account_id, generation, account_path)
    previous: Dict[str, sqlite3.Row] = {}
    compared = False
    if previous_generation:
        previous = _run_rows(conn, account_id, previous_generation, account_path)
        compared = bool(previous) or conn.execute(
            "SELECT 1 FROM baseline_results WHERE account_id = ? AND generation = ? LIMIT 1",
            (account_id, previous_generation),
        ).fetchone() is not None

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
