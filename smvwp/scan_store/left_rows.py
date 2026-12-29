"""합계에 들지 않은 곳의 기록 (`baseline_left_out`) - 종류와 뜻은 `smvwp.left_out`.

바퀴(세대)마다 남고 그 바퀴와 함께 지운다. 폴더를 다시 재면 그 아래 옛 줄도 함께 걷는다
(`results.drop_rows_under`) - 이제 열리는 곳이 못 읽은 곳으로 남지 않게."""

from __future__ import annotations

import sqlite3
from typing import Dict, Iterable, List, NamedTuple, Optional

from .. import left_out
from .db import utc_now_iso

TABLE = "baseline_left_out"


class Saved(NamedTuple):
    """남긴 줄 하나 - `left_out.Row` 에 주인 이름과, 그 자리가 든 폴더에서 읽은 양."""

    kind: str
    path: str
    reason: str
    count: int
    size_kb: Optional[int]
    folder_kb: Optional[int]
    owner: str
    mode: Optional[int]
    note: str


def save(conn: sqlite3.Connection, account_id: str, generation: int, rows: Iterable[left_out.Row],
         owners: Optional[Dict[int, str]] = None, folder: str = "", folder_kb: Optional[int] = None,
         commit: bool = True) -> int:
    """줄들을 넣는다 (같은 자리 · 종류는 덮는다). `owners` 는 `{uid: 이름}`, `folder_kb` 는 이 줄들이 나온 폴더 `folder` 에서
    읽은 양 (다 못 쟀으면 None). `folder` 자신을 못 열었으면 읽은 양이 아무 말도 하지 않는다 - 비워 둔다."""

    names = owners or {}
    now = utc_now_iso()
    values = [
        (account_id, generation, row.path, row.kind, row.reason, int(row.count), row.size_kb,
         None if row.kind == left_out.DIR and row.path == folder else folder_kb,
         names.get(row.uid, "") if row.uid is not None else "", row.mode, row.note, now)
        for row in rows
    ]
    if values:
        conn.executemany(
            f"INSERT OR REPLACE INTO {TABLE} (account_id, generation, path, kind, reason, count, size_kb, folder_kb, "
            "owner, mode, note, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values)
        if commit:
            conn.commit()
    return len(values)


def rows(conn: sqlite3.Connection, account_id: str, generation: int) -> List[Saved]:
    """그 바퀴의 줄들 (경로순). 이름은 계정마다 `left_out.KEPT_PER_ACCOUNT` 까지라 다 읽어도 작다."""

    return [Saved(row["kind"], row["path"], row["reason"] or "", row["count"] or 0, row["size_kb"], row["folder_kb"],
                  row["owner"] or "", row["mode"], row["note"] or "")
            for row in conn.execute(
                f"SELECT kind, path, reason, count, size_kb, folder_kb, owner, mode, note FROM {TABLE} "
                "WHERE account_id = ? AND generation = ? ORDER BY path, kind", (account_id, generation))]


def budget(conn: sqlite3.Connection, account_id: str, generation: int) -> left_out.Budget:
    """이 바퀴에 아직 남길 수 있는 몫 - 이어 재는 바퀴면 이미 남긴 것을 뺀다."""

    used = {row[0]: row[1] for row in conn.execute(
        f"SELECT kind, COUNT(*) FROM {TABLE} WHERE account_id = ? AND generation = ? GROUP BY kind",
        (account_id, generation))}
    return left_out.Budget(sum(count for kind, count in used.items() if kind in left_out.UNREAD),
                           sum(count for kind, count in used.items() if kind in left_out.SKIPPED))


def clear(conn: sqlite3.Connection, account_id: str, generation: int, commit: bool = True) -> None:
    conn.execute(f"DELETE FROM {TABLE} WHERE account_id = ? AND generation = ?", (account_id, generation))
    if commit:
        conn.commit()
