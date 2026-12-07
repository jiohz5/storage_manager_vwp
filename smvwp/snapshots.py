"""스냅샷 폴더는 재지 않는다 - 이름이 `.snapshot` 으로 시작하는 폴더와 `.zfs` · `.ckpt`.

## 왜

파일시스템이 만들어 둔 과거 시점의 사본이다. 세면 같은 데이터를 스냅샷 세대만큼 여러 번
센다 - 계정 크기가 실제(df)보다 몇 배로 부풀고, 사본 안의 run 폴더가 'run 폴더별' 에 따로
잡혀 run 합계가 계정 전체보다 커진다 (2026-12-08 실기 "run 폴더별 용량이 전체 용량보다 더
크게 나온다"). 대개 읽기 전용이라 정리할 대상도 아니다.

예전에는 이름이 꼭 `.snapshot` 인 것만 뺐다. 스토리지에 따라 `.snapshots` (GPFS fileset
루트, snapper) 나 `.snapshot_daily` 처럼 붙여 쓰기도 해서, 계정 바로 아래의 그것을 체크포인트로
깔고 통째로 쟀다. 이제 `.snapshot` 으로 **시작하면** (대소문자 무관) 어느 깊이에서든 뺀다.

순회(`walker`) · `du` · 체크포인트 깔기와 쪼개기(`detail_scan.list_immediate_subdirs`) ·
이름 목록 · 진단이 모두 이 규칙 하나를 쓴다 - 한쪽만 빼면 둘이 다른 값을 내고 그 차이가
'크기가 다르다' 로 보고된다 (`probe.du_command` 의 0.543% 이야기).
"""

from __future__ import annotations

from typing import List

# 이름이 꼭 이것이면 뺀다.
NAMES = frozenset({".snapshot", ".zfs", ".ckpt"})
# 이것으로 시작하면 뺀다 (대소문자 무관) - `.snapshots`, `.snapshot_daily`, `.SNAPSHOT` ...
PREFIX = ".snapshot"
# `du --exclude` 는 경로의 이름 조각마다 glob 으로 맞춘다. 대소문자를 글자마다 [] 로 준다.
# 꼭 맞는 이름도 그대로 둔다 - 마지막 glob 이 `.snapshot` 도 덮지만, 명령을 읽는 사람이
# (그리고 예전 시험이) `--exclude=.snapshot` 을 바로 찾을 수 있게.
DU_PATTERNS = tuple(sorted(NAMES)) + (".[sS][nN][aA][pP][sS][hH][oO][tT]*",)


def is_snapshot_dir(name: str) -> bool:
    """디렉터리 **이름** 하나가 스냅샷 폴더인가."""

    name = name or ""
    return name in NAMES or name.lower().startswith(PREFIX)


def in_snapshot(path: str) -> bool:
    """경로의 어느 조각이든 스냅샷 폴더인가."""

    return any(is_snapshot_dir(part) for part in (path or "").replace("\\", "/").split("/"))


def du_excludes() -> List[str]:
    """`du` 에 붙일 `--exclude=…` 들."""

    return [f"--exclude={pattern}" for pattern in DU_PATTERNS]
