"""한 바퀴(세대)의 폴더 줄을 읽는 길 - 남의 쓰기를 오래 세우지 않게 (2026-12-29).

큰 계정은 한 바퀴가 수백만 줄이다. SELECT 하나로 다 읽으면 끝날 때까지 읽기 잠금을 쥐고, NFS 에서 쓰는 저널(DELETE)에서는
그동안 남의 commit 이 기다린다 - 30초를 넘으면 `database is locked` 다. 그래서 여기서는 문장 하나가 오래 돌지 않는다.

- 다 봐야 하면 `every` - 경로 차례로 `PAGE_ROWS` 줄씩. 쪽 사이에는 잠금을 놓아 기다리던 쓰기가 들어간다.
- 큰 폴더만 보면 되면 `big` - 깊이마다 크기 인덱스로. 바퀴의 나머지는 안 읽는다.
- 아는 경로의 줄이면 `at`, 그 폴더 안을 적었나는 `opened`, 가장 깊은 줄은 `deepest`.

끝낸 바퀴의 줄은 바뀌지 않으니 나눠 읽어도 같은 답이다 (지워지는 것은 옛 바퀴뿐이다)."""

from __future__ import annotations

import sqlite3
from typing import Dict, Iterable, Iterator, List, Optional

PAGE_ROWS = 20_000
PATHS_AT_ONCE = 500       # 한 문장에 넣는 값 (SQLite 의 한도는 판에 따라 999 부터)

_LAP = "FROM baseline_results WHERE account_id = ? AND generation = ?"


def every(conn: sqlite3.Connection, account_id: str, generation: Optional[int], columns: str,
          under: Optional[str] = None) -> Iterator[sqlite3.Row]:
    """그 바퀴의 줄 전부를 경로 차례로 (`under` 면 그 폴더 안만, 자신은 빼고). `columns` 에 `path` 가 있어야 한다.

    `under + "/"` 부터 `under + "0"` 앞까지가 정확히 그 안이다 ('0' 은 '/' 다음 글자)."""

    after, compare = ("", ">=") if under is None else (under + "/", ">")
    bound, last = ("", ()) if under is None else (" AND path < ?", (under + "0",))
    while True:
        rows = conn.execute(f"SELECT {columns} {_LAP} AND path {compare} ?{bound} ORDER BY path LIMIT ?",
                            (account_id, generation, after, *last, PAGE_ROWS)).fetchall()
        yield from rows
        if len(rows) < PAGE_ROWS:
            return
        after, compare = rows[-1]["path"], ">"


def big(conn: sqlite3.Connection, account_id: str, generation: int, min_kb: int, columns: str) -> List[sqlite3.Row]:
    """`min_kb` 이상인 폴더의 줄만 (차례는 정해지지 않는다).

    먼저 인덱스만 읽어 줄 번호를 모으고, 그 줄들을 표에 놓인 차례로 조금씩 읽는다."""

    lap = (account_id, generation)
    found: List[int] = []
    depth = conn.execute(f"SELECT MIN(depth) {_LAP}", lap).fetchone()[0]
    while depth is not None:
        found += [row[0] for row in conn.execute(f"SELECT rowid {_LAP} AND depth = ? AND size_kb >= ?",
                                                 (*lap, depth, min_kb))]
        depth = conn.execute(f"SELECT MIN(depth) {_LAP} AND depth > ?", (*lap, depth)).fetchone()[0]
    found += [row[0] for row in conn.execute(f"SELECT rowid {_LAP} AND depth IS NULL AND size_kb >= ?",
                                             (*lap, min_kb))]
    rows: List[sqlite3.Row] = []
    for ids in _portions(sorted(found)):
        # `+` - 줄 번호로 찾고 나머지는 거르기만 (그사이 지워진 번호를 남이 다시 쓸 수 있어 본다)
        rows += conn.execute(f"SELECT {columns} FROM baseline_results WHERE rowid IN ({_marks(ids)}) "
                             "AND +account_id = ? AND +generation = ?", (*ids, *lap)).fetchall()
    return rows


def at(conn: sqlite3.Connection, account_id: str, generation: int, paths: Iterable[str],
       columns: str) -> Dict[str, sqlite3.Row]:
    """그 경로들의 줄 `{경로: 줄}` - 없는 것은 빠진다. `columns` 에 `path` 가 있어야 한다."""

    return {
        row["path"]: row
        for some in _portions(sorted(set(paths)))
        for row in conn.execute(f"SELECT {columns} {_LAP} AND path IN ({_marks(some)})",
                                (account_id, generation, *some))
    }


def inside(conn: sqlite3.Connection, account_id: str, generation: int, folder: str, columns: str,
           seps: str = "/") -> List[sqlite3.Row]:
    """그 폴더 안에 적힌 줄 하나 (없으면 빈 것)."""

    for sep in seps:
        rows = conn.execute(f"SELECT {columns} {_LAP} AND path > ? AND path < ? LIMIT 1",
                            (account_id, generation, folder + sep, folder + chr(ord(sep) + 1))).fetchall()
        if rows:
            return rows
    return []


def opened(conn: sqlite3.Connection, account_id: str, generation: int, folder: str) -> bool:
    """그 바퀴가 이 폴더 안의 줄을 하나라도 남겼나 = 안을 열어 봤나."""

    return bool(inside(conn, account_id, generation, folder, "1"))


def deepest(conn: sqlite3.Connection, account_id: str, generation: int, columns: str) -> List[sqlite3.Row]:
    """그 바퀴에서 가장 깊은 줄 하나 (바퀴가 비었으면 빈 것)."""

    return conn.execute(f"SELECT {columns} {_LAP} ORDER BY depth DESC LIMIT 1", (account_id, generation)).fetchall()


def generations(conn: sqlite3.Connection, account_id: str) -> List[int]:
    """결과가 남은 세대들, 새것부터. `DISTINCT` 는 계정의 줄을 다 훑는다 - 세대 수만큼만 묻는다."""

    found: List[int] = []
    row = conn.execute("SELECT MAX(generation) FROM baseline_results WHERE account_id = ?", (account_id,)).fetchone()
    while row[0] is not None:
        found.append(int(row[0]))
        row = conn.execute("SELECT MAX(generation) FROM baseline_results WHERE account_id = ? AND generation < ?",
                           (account_id, found[-1])).fetchone()
    return found


def exists(conn: sqlite3.Connection, account_id: str, generation: Optional[int]) -> bool:
    """그 바퀴의 줄이 하나라도 있나."""

    return conn.execute(f"SELECT 1 {_LAP} LIMIT 1", (account_id, generation)).fetchone() is not None


def _portions(values: List) -> Iterator[List]:
    for start in range(0, len(values), PATHS_AT_ONCE):
        yield values[start:start + PATHS_AT_ONCE]


def _marks(values: List) -> str:
    return ", ".join("?" * len(values))
