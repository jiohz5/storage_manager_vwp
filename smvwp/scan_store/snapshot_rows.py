"""계정 바로 아래 스냅샷 폴더의 기록을 걷어낸다 (`drop_snapshot_rows`, 2026-12-08).

## 왜

예전 규칙은 이름이 꼭 `.snapshot` 인 것만 뺐다. 계정 바로 아래의 `.snapshots` 나
`.snapshot_daily` 는 체크포인트로 깔려 통째로 재졌고, 사본 안의 run 폴더가 'run 폴더별' 에
따로 잡혀 run 합계가 계정 전체보다 커졌다. 이제 재지 않지만 (`smvwp.snapshots`), 이미 남은
기록이 그대로면

- 지난 바퀴와 견줄 때 그 폴더가 통째로 '줄었다' 가 되고 (사본이 수십 TB 면 그만큼),
- 다음 바퀴가 끝날 때까지 'run 폴더별' · 큰 파일 · 잰 합계가 계속 부푼 채로 보인다.

그래서 **모든 세대에서** 걷어낸다 - 지난 바퀴와 이번 바퀴가 같은 규칙으로 맞는다. 계정 바로
아래 폴더는 체크포인트 루트라 그 아래 줄만 지우면 잰 합계(깊이 0 의 합)에서도 깨끗이 빠진다.
더 깊은 자리의 스냅샷은 조상 폴더의 크기에 이미 들어 있어 걷어낼 수 없다 - 다음 바퀴가
고친다. 사람별 합계(`baseline_owners`)도 나눌 수 없어 다음 바퀴까지 그대로다.

지우는 것은 우리 DB 의 줄뿐이다 - 사용자 파일은 건드리지 않는다.
"""

from __future__ import annotations

import sqlite3
from typing import Dict, List, Set

from .. import snapshots

# 세대마다 경로 범위로 지우는 표 - 기본 키가 (account_id, generation, path) 라 범위 하나다.
_GENERATION_TABLES = ("baseline_results", "baseline_large_files", "baseline_large_dirs",
                      "baseline_verify_files")


def _generations(conn: sqlite3.Connection, account_id: str) -> List[int]:
    """그 계정에 줄이 남아 있는 세대들 - 표마다 따로 (세대가 표마다 다르게 남을 수 있다).

    `DISTINCT` 는 계정의 줄을 다 훑는다 (수백만 줄). 기본 키가 (계정, 세대, 경로) 라
    '이것보다 큰 세대 중 가장 작은 것' 은 색인 한 번으로 찾는다 - 세대 수(대개 둘)만큼만 묻는다."""

    found: Set[int] = set()
    for table in _GENERATION_TABLES + ("scan_checkpoints",):
        last = None
        while True:
            if last is None:
                row = conn.execute(
                    f"SELECT MIN(generation) FROM {table} WHERE account_id = ?", (account_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    f"SELECT MIN(generation) FROM {table} WHERE account_id = ? AND generation > ?",
                    (account_id, last),
                ).fetchone()
            if row is None or row[0] is None:
                break
            last = int(row[0])
            found.add(last)
    return sorted(found)


def _snapshot_tops(conn: sqlite3.Connection, account_id: str, root: str,
                   generations: List[int]) -> Set[str]:
    """계정 바로 아래 스냅샷 폴더 경로들 - 체크포인트와 깊이 0 줄에서 찾는다.

    쪼개진 스냅샷 폴더는 자기 줄이 없고 자식들이 깊이 0 이다 - 경로의 첫 조각을 본다.
    대소문자는 `snapshots.is_snapshot_dir` 가 가린다."""

    candidates: Set[str] = {
        row[0] for row in conn.execute(
            "SELECT path FROM scan_checkpoints WHERE account_id = ? AND path > ? AND path < ?",
            (account_id, root + "/", root + "0"),
        )
    }
    for generation in generations:
        candidates.update(
            row[0] for row in conn.execute(
                "SELECT path FROM baseline_results "
                "WHERE account_id = ? AND generation = ? AND depth = 0",
                (account_id, generation),
            )
        )
    tops: Set[str] = set()
    prefix = root + "/"
    for path in candidates:
        path = (path or "").rstrip("/")
        if not path.startswith(prefix):
            continue
        first = path[len(prefix):].split("/", 1)[0]
        if first and snapshots.is_snapshot_dir(first):
            tops.add(prefix + first)
    return tops


def drop_snapshot_rows(conn: sqlite3.Connection, account_id: str, account_path: str) -> Dict:
    """계정 바로 아래 스냅샷 폴더의 기록을 모든 세대에서 지운다. 커밋은 부르는 쪽이.

    `{"dirs": [지운 폴더 이름], "rows": 지운 줄 수}` 를 준다 (없으면 빈 목록과 0)."""

    root = (account_path or "").rstrip("/")
    if not root:
        return {"dirs": [], "rows": 0}
    generations = _generations(conn, account_id)
    tops = _snapshot_tops(conn, account_id, root, generations)
    removed = 0
    for top in sorted(tops):
        # 그 폴더 자신과 그 아래 - `/` 다음 글자가 `0` 이라 '…/' 이상 '…0' 미만이 그 아래다.
        low, high = top + "/", top + "0"
        for table in _GENERATION_TABLES:
            for generation in generations:
                removed += conn.execute(
                    f"DELETE FROM {table} WHERE account_id = ? AND generation = ? "
                    "AND (path = ? OR (path > ? AND path < ?))",
                    (account_id, generation, top, low, high),
                ).rowcount
        removed += conn.execute(
            "DELETE FROM scan_checkpoints WHERE account_id = ? "
            "AND (path = ? OR (path > ? AND path < ?))",
            (account_id, top, low, high),
        ).rowcount
        removed += conn.execute(
            "DELETE FROM folder_history WHERE account_id = ? "
            "AND (path = ? OR (path > ? AND path < ?))",
            (account_id, top, low, high),
        ).rowcount
        # 최근 늘어난 곳의 줄도 (`changes`) - 스냅샷이 '없어진 폴더' 로 남지 않게.
        removed += conn.execute(
            "DELETE FROM size_changes WHERE account_id = ? "
            "AND (path = ? OR (path > ? AND path < ?))",
            (account_id, top, low, high),
        ).rowcount
    return {"dirs": sorted(top[len(root) + 1:] for top in tops), "rows": removed}
