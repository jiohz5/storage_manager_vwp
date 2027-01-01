"""파이썬 병렬 디렉터리 순회 - `du -k --max-depth=N`의 대체 엔진.

## 왜 만들었나

반입 대상이 NFS다. 병목은 디스크 탐색이 아니라 **파일 하나당 `getattr` RPC
왕복**이고, 메타데이터 연산은 읽기·쓰기와 달리 파이프라이닝이 되지 않는다.
`du`는 디렉터리를 한 줄로 걷기 때문에 언제나 요청이 **하나만** 떠 있다 -
실기의 RPC 슬롯 상한이 128인데 그중 1개만 쓴다.

실측이 이를 확인해 준다: 같은 트리에서 병렬 walker(gdu)가 `du`보다 4배 빨랐다.

## 왜 스레드인가 (프로세스가 아니라)

`os.stat`은 I/O 대기라 호출 중에 GIL이 풀린다. NFS에서는 시간의 대부분이
네트워크 왕복이므로 스레드만으로 요청을 여러 개 띄울 수 있다. multiprocessing은
pickle 직렬화와 프로세스 생성 비용만 더하고, 얻는 것이 없다.

## 왜 순회 한 번이 세 번보다 훨씬 나은가

지금은 같은 트리를 밤마다 최대 세 번 걷는다 - `du`(크기), `find`(변경 파일),
검색 인덱스(이름). 한 번 걸으면 `st_blocks`·`st_mtime`·`st_ino`가 모두 함께
나온다. 병렬 이전에 **순회 횟수 자체가 1/3**이 된다.

## `du`와 같은 값을 내는 규칙

- 크기는 `st_size`가 아니라 **`st_blocks * 512`**다. 실제 점유 블록이라 희소
  파일과 파일시스템 오버헤드가 반영된다. `du`가 세는 것이 이것이다.
- **하드링크는 한 번만** 센다. `du`도 실행 하나 안에서는 그렇게 한다. 지금
  체크포인트 분할이 만들고 있는 이중 계산도 이 방식이면 사라진다.
- 심링크는 따라가지 않는다.
- 스냅샷 디렉터리는 내려가지 않는다.

## 시간 초과 때 무엇을 남기는가

**완료된 디렉터리만 낸다.** `du`가 디렉터리를 다 센 뒤에 그 줄을 찍는 것과 같은
성질이고, 야간 스캔의 재개 설계가 이 성질에 기대고 있다 (완료된 것은 신뢰할 수
있으므로 저장하고, 나머지만 다시 큐에 넣는다).

그러려면 **깊이 우선**이어야 한다 (`_next`). 넓이 우선으로는 끊기는 순간 끝난
폴더가 거의 없다 - 한동안 그랬고, 끊긴 체크포인트마다 그 시간이 통째로 버려졌다.

## 메모리

쥐고 있는 것은 결과로 낼 깊이까지의 노드와, 지금 내려가는 길의 형제들뿐이다.
디렉터리 수에 비례해 늘지 않는다 (`_kept`).

그래서 "이 디렉터리가 끝났는가"를 직접 센다 - 하위 디렉터리가 모두 끝나고 제
파일을 다 셌을 때 완료다. gdu가 못 하는 것이 정확히 이것이라(트리를 메모리에 다
만든 뒤 한 번에 내보낸다) 갈아탈 수 없었다.
"""

from __future__ import annotations

import heapq
import logging
import os
import threading
import time
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Set

from . import left_out, partial_read, workflow
from .search_index import line as name_line

logger = logging.getLogger(__name__)

# `st_blocks`(512바이트 단위 실제 점유)는 POSIX 전용이다. 반입 대상은 리눅스라
# 실전에서는 항상 있지만, 개발 PC(Windows)에서 구조를 확인할 수 있어야 하므로
# 없으면 파일 크기를 블록 경계로 올림해 흉내 낸다. 그 값은 `du`와 일치하지
# 않으므로 개발 환경 전용이다.
HAVE_ST_BLOCKS = hasattr(os.stat(os.curdir), "st_blocks")
FALLBACK_BLOCK_SIZE = 4096

# 순회 하나가 기억할 "가장 큰 파일" 개수.
#
# 화면과 보고서가 보여 줄 수 있는 양이 상한이다 - 수천 개를 모아 봐야 아무도
# 안 읽고 메모리만 쓴다. 힙에 올려 두므로 이 수를 넘으면 가장 작은 것이 밀려
# 나간다(전체 정렬을 하지 않는다).
#
# 50 이었다. 20~30TB 계정에서 50개는 "큰 파일이 저것밖에 안 되나" 였다 (실기). 힙이라
# 개수를 늘려도 파일마다 드는 값은 그대로다 (가장 작은 것과 한 번 견줄 뿐).
LARGEST_FILES_KEPT = 300

# 순회 하나가 기억할 "바로 든 파일이 많은 폴더" 개수와 바닥.
#
# 큰 파일만으로는 **작은 파일이 잔뜩 모인 곳**이 안 보인다 - 100MB 짜리 수백 개, 1MB
# 짜리 수만 개는 하나하나는 목록에 못 들지만 모이면 수백 GB 다. 폴더마다 **바로 든
# 파일**(하위 폴더 제외)의 합을 이미 세고 있으므로(`own_blocks`) 큰 것만 붙잡는다.
# 깊이와 상관없다 - 깊이 3 아래 폴더도 잡힌다 (폴더 기록은 깊이 3 까지다).
LARGEST_DIRS_KEPT = 200
LARGEST_DIR_MIN_KB = 1024 * 1024   # 1GB
_MIN_DIR_BLOCKS = LARGEST_DIR_MIN_KB * 2

# 이보다 작은 파일은 후보로도 보지 않는다.
#
# 작은 파일이 수십만 개인 트리에서 힙을 계속 흔들면 순회 자체가 느려진다.
# 어차피 "비정상적으로 큰 파일"을 찾는 것이므로 바닥을 깔아 두는 편이 맞다.
LARGEST_FILE_MIN_KB = 100 * 1024   # 100MB
_MIN_BLOCKS = LARGEST_FILE_MIN_KB * 1024 // 512

# 알림을 놓쳤을 때를 대비한 안전망. 정상 흐름에서는 알림으로 깨어나므로
# 이 시간만큼 기다리는 일이 없다.
WAIT_TIMEOUT_SECONDS = 0.05

# 걷는 중에 '멈출까?' (`should_stop` - 안전 중지 요청 · 잠금 잃음) 를 묻는 간격. 묻는 것은 NFS 위
# 파일을 읽는 일이라 디렉터리마다는 아니고, 이 간격에 스레드 하나만 묻는다. 이보다 빨리 끝나는
# 폴더는 한 번도 묻지 않는다 (폴더 사이의 물음이 이미 있다). 예전에는 폴더 사이에서만 물어, 큰
# 폴더 하나(최대 `detail_task_timeout_seconds` 15분)를 다 걷고서야 멈췄다 - setup_cron 이 늘 15분을
# 기다렸다 (2026-12-10 사용자 "셋업크론이 15분까지 보통 계속 기다리게 하네").
STOP_CHECK_SECONDS = 5.0

# 멈춤(`stop` · 안전 중지 물음)이 선 뒤에는 읽던 폴더도 이만큼 항목마다 보고 버린다. 폴더 사이에서만
# 보면 파일이 수십만인 폴더 하나를 다 읽어야 나왔다 - 부하 시험 갈래가 단계 끝 뒤 30초 안에 못
# 돌아와 7갈래 · 32스레드 단계가 모두 '끊김' 이 되었다 (2026-12-14 실기 T1214.1). 버린 폴더는 끝나지
# 않은 폴더라 결과에 들지 않는다 (시간이 다 된 것과 같다).
STOP_ENTRY_MASK = 0xFF

# 부하 안전장치가 '지금 몇 스레드가 일해도 되나' (`hold`) 를 이 간격에 한 스레드가 묻는다. 묻는 것은
# 공유 값 몇 개라 NFS 를 타지 않는다 - 멈춤이 1초 안에 듣게 (2026-12-16 사용자 "잘못 걸었다 싶으면 즉시
# 안전장치 발동해서 중지"). 쉬는 스레드는 `PARK_SECONDS` 마다 다시 본다.
HOLD_CHECK_SECONDS = 1.0
PARK_SECONDS = 0.2
# `hold` 가 이 값을 내면 그만 걷는다 (시간창이 끝났다 - 쉬던 자리에서 시간이 다 된 것처럼 접는다).
HOLD_GIVE_UP = -1

# 이만큼 아무것도 못 읽은 스레드는 답 없는 저장소에 붙들린 것이다. 남은 스레드가 모두 그렇거나, 끝낼 때(폴더
# 예산 · 멈춤)가 됐는데 그런 스레드만 남았으면 두고 나온다. 예전에는 돌아올 때까지 끝없이 기다려, 끊긴 마운트
# 하나가 든 계정은 밤마다 같은 자리에서 밤을 다 썼다 (2026-12-26 점검). 파일서버가 넘어가는 몇 분(takeover)은
# 견딘다. 큰 폴더를 읽느라 늦는 것은 읽고 있으니 기다린다 (`STOP_ENTRY_MASK` 항목마다 살아 있다고 적는다).
STUCK_SECONDS = 300.0
# 걷는 스레드들을 기다리는 쪽이 '끝낼 때가 됐나' 를 보는 간격. 다 나오면 곧바로 안다.
WATCH_SECONDS = 1.0


DAY = 86400


class _Abandoned(Exception):
    """멈춤이 서서 읽던 폴더를 버린다 - `_worker` 가 받아 나온다."""


def _merge_owners(node, owners: dict) -> None:
    """`owners` (`{uid: [블록, 파일 수]}`) 를 노드의 몫에 더한다 (`_tree_lock` 안에서)."""

    if node.owners is None:
        node.owners = {}
    for uid, (block_count, count) in owners.items():
        tally = node.owners.get(uid)
        if tally is None:
            node.owners[uid] = [block_count, count]
        else:
            tally[0] += block_count
            tally[1] += count


def _newest(hits: List) -> List:
    """검증 파일을 새것부터, 상한(`verify_files.KEPT_PER_WALK`)까지."""

    from . import verify_files

    return sorted(hits, key=lambda hit: -hit.mtime)[:verify_files.KEPT_PER_WALK]


def disk_blocks(info) -> int:
    """`du`가 세는 512바이트 블록 수."""

    if HAVE_ST_BLOCKS:
        return info.st_blocks
    rounded = -(-info.st_size // FALLBACK_BLOCK_SIZE) * FALLBACK_BLOCK_SIZE
    return rounded // 512


@dataclass(slots=True)
class _Node:
    """순회 중인 디렉터리 하나의 상태.

    `slots` - 디렉터리마다 하나씩 생기므로 `__dict__` 를 두지 않는다 (수백만 개가
    잠깐씩이라도 떠 있는 물건이다)."""

    path: str
    depth: int
    parent: Optional["_Node"]
    blocks: int = 0              # 자기 파일 + 완료된 자식들의 합
    # 아래 넷은 같은 stat 에서 곁다리로 모은다 (파일서버에 더 묻지 않는다).
    own_blocks: int = 0          # 이 폴더에 직접 있는 파일 + 폴더 자신
    files: int = 0               # 파일 수 (자기 것 + 완료된 자식들)
    reused: int = 0              # 그 가운데 폴더 기억에서 꺼낸 것 (`dir_memo` - 다시 읽지 않았다)
    newest: float = 0.0          # 가장 최근에 바뀐 파일의 수정 시각 (없으면 0)
    cold_blocks: int = 0         # 오래 안 바뀐 파일들의 블록 (`cold_days`)
    # 파일 주인(uid)별 `[블록, 파일 수]` - 자기 것 + 완료된 자식들. 끝나면 부모로 합쳐
    # 올리고 자기 것은 버린다 (깊이 우선이라 떠 있는 노드는 몇 개뿐이다).
    owners: Optional[dict] = None
    pending_children: int = 0
    scanned: bool = False        # 자기 디렉터리를 읽었는가
    complete: bool = False
    kept: bool = False           # 결과로 낼 줄인가 (`_kept` 에 들었는가)
    # 자기나 조상이 과제 run 폴더인가 - run 안의 `_run_` 이름(작업 산출물)을 또 run 으로
    # 보고 그 아래를 남기지 않게 (`_keeps_for_backup_match`).
    in_run: bool = False


@dataclass
class WalkOutcome:
    """순회 한 번의 결과.

    `detail_scan.DuTreeOutcome`과 같은 모양이라 그대로 바꿔 끼울 수 있다.
    """

    entries: List[tuple] = field(default_factory=list)   # (경로, KB)
    root_size_kb: Optional[int] = None
    completed: bool = False
    timed_out: bool = False
    # 시간이 아니라 '멈춰' 로 끊겼다 (`should_stop` · `stop()`) - 그때는 `timed_out` 도 참
    stopped: bool = False
    # 답 없는 저장소에 붙들린 스레드를 두고 나왔다 (`STUCK_SECONDS`) - 이 폴더에는 더 묻지 않는다
    stuck: bool = False
    partial: bool = False         # 권한 등으로 일부를 못 읽었는가
    error_message: Optional[str] = None
    file_count: int = 0           # 읽은 파일 - 끊겨 결과에 못 든 폴더의 것까지
    dir_count: int = 0
    kept_files: int = 0           # 그 가운데 폴더 기억에서 꺼낸 것 (`dir_memo` - 다시 읽지 않았다)
    measured_files: int = 0       # 그 가운데 측정 단위로 낸 것 (`units`) - 끊기면 나머지는 다시 읽는다
    parked_seconds: float = 0.0   # 부하 안전장치로 모두 선 시간
    unreadable: int = 0
    # 아래는 진단용 - 스캔 자체는 쓰지 않는다 (`probe` 참고).
    # 가장 큰 파일 `(KB, 경로)` 목록, 큰 것부터. 순회 중에 곁다리로 모은다.
    largest_files: List[tuple] = field(default_factory=list)
    # 바로 든 파일이 많은 폴더 `(KB, 경로, 파일 수)` 목록, 큰 것부터 (하위 폴더 제외).
    largest_dirs: List[tuple] = field(default_factory=list)
    # 검증 파일 (`verify_files.Hit`) - 이름 규칙에 맞은 로그 · 결과, 새것부터 (검증별 화면).
    verify_files: List = field(default_factory=list)
    hardlink_files: int = 0   # nlink>1 이라 중복 검사를 거친 파일 수
    logical_bytes: int = 0    # st_size 합. 점유 블록과 벌어지면 희소/작은 파일
    max_depth_seen: int = 0   # 루트를 0으로 본 가장 깊은 디렉터리
    # `entries` 의 경로마다 `{files, newest, cold_kb, own_kb}` - 파일 수, 가장 최근
    # 수정 시각(epoch, 없으면 None), 오래 안 바뀐 양, 폴더에 직접 있는 파일의 크기.
    details: dict = field(default_factory=dict)
    # 파일 주인(uid)별 `{uid: (KB, 파일 수)}` - 이 순회가 **측정 단위로 낸 것**의 몫.
    # 루트가 끝났으면 루트 전체, 끊겼으면 끝난 바로 아래 폴더들의 합이다 (크기와 같은
    # 규칙 - 안 끝난 자식은 다시 재므로 두 번 세지 않는다). 폴더 자신의 블록은 뺀다.
    owners: dict = field(default_factory=dict)
    # 합계에 들지 않은 곳 (`left_out.Row`) - 못 연 폴더 · 정보를 못 읽은 파일이 든 폴더 · 규칙으로 뺀 스냅샷 폴더.
    left_out: List = field(default_factory=list)
    # 걷던 폴더에 바로 든 파일 `(수, KB)` - 끊겨 아래 폴더로 나뉘면 이 파일들은 어느 폴더의 크기에도 안 든다. 그 폴더를
    # 끝까지 못 읽었으면 None.
    loose: Optional[tuple] = None


class ParallelWalker:
    """디렉터리 큐를 여러 스레드가 나눠 훑는다."""

    def __init__(
        self,
        root: str,
        max_depth: int = 3,
        workers: int = 4,
        timeout_seconds: Optional[float] = None,
        exclude_names: Optional[Set[str]] = None,
        cold_days: int = 180,
        deep_min_kb: Optional[int] = None,
        run_min_kb: Optional[int] = None,
        watch_names: Optional[Set[str]] = None,
        names=None,
        exclude: Optional[Callable[[str], bool]] = None,
        should_stop: Optional[Callable[[], bool]] = None,
        verify=None,
        memo=None,
        hold: Optional[Callable[[], int]] = None,
    ):
        self.root = root.rstrip("/") or root
        # 부하 안전장치 (`loadguard`) - 지금 일해도 되는 스레드 수. 그보다 뒤 번호의 스레드는 다음 폴더
        # 앞에서, 큰 폴더를 읽던 스레드는 `STOP_ENTRY_MASK` 항목마다 제자리에 선다 (읽던 것은 버리지
        # 않는다). 0 이면 모두 서고, 모두 선 동안은 폴더 예산(`timeout_seconds`)이 흐르지 않는다.
        self._hold = hold
        self._allowed: Optional[int] = None
        self._held_at: Optional[float] = None
        self._parked_since: Optional[float] = None
        self._hold_lock = threading.Lock()
        self.parked_seconds = 0.0
        # 폴더 기억 (`dir_memo.Memo`, 백업 계정) - 폴더 시각이 지난번 읽었을 때와 같으면 다시 읽지
        # 않고 기억을 쓴다. 다시 읽은 폴더는 기억에 넘긴다.
        self._memo = memo
        # 검증 파일 이름 규칙 (`verify_files.Matcher`) - 있으면 파일 이름을 맞춰 보고, 폴더를 다
        # 읽은 뒤 그 폴더의 로그 · 결과를 남긴다. 이름 계산뿐이라 파일서버에 더 묻지 않는다.
        self._verify = verify if verify else None
        self._verify_hits: List = []
        # 걷는 중에 물을 '멈출까?' - 참이면 시간이 다 된 것과 같은 길로 접는다 (`STOP_CHECK_SECONDS`)
        self._should_stop = should_stop
        self._asked_at: Optional[float] = None
        self._ask_lock = threading.Lock()
        self._stopped = False
        # 이름 목록 (`search_index.Chunk`) - 있으면 디렉터리를 끝까지 읽을 때마다 거기서 본
        # 이름을 넘긴다. 따로 훑지 않고 이 순회가 본 것을 그대로 (2026-12-06).
        self._names = names
        self.max_depth = max_depth
        # 이보다 오래 안 바뀐 파일을 '오래된 것' 으로 센다. 기준 시각은 순회를 시작할
        # 때 한 번 정한다 (도는 동안 기준이 움직이면 같은 나이의 파일이 갈린다).
        self._cold_before = time.time() - max(0, cold_days) * 86400
        # 깊이 제한 아래라도 이 크기를 넘는 폴더는 남긴다 (None 이면 깊이만 본다).
        # 큰 폴더의 조상도 크므로 사슬이 끊기지 않는다.
        self._deep_min_blocks = deep_min_kb * 2 if deep_min_kb else None
        # run 폴더 안에서는 이 크기를 넘는 폴더를 깊이와 무관하게 남긴다 - run 폴더 화면이
        # run 을 펼쳐 '이 안에서 무엇이 큰가' 를 보여 준다. 조상도 그만큼 크므로 사슬이
        # 이어진다 (run 바로 아래는 `_keeps_for_backup_match` 가 이미 남긴다).
        self._run_min_blocks = run_min_kb * 2 if run_min_kb else None
        # 이 이름의 폴더는 깊이와 무관하게 (조상과 함께) 남긴다 - 백업 쪽 계정에서
        # 프로젝트의 `run/BACKUP` 아래 이름을 찾게 (`health.watch_names`). 백업 계정은
        # `연도/팀/과제/<항목>` 처럼 run 없이 깊이 4 이상에 항목을 두기도 한다.
        self.watch_names = frozenset(watch_names or ())
        self.workers = max(1, workers)
        self.timeout_seconds = timeout_seconds
        self.exclude_names = exclude_names or set()
        # 이름으로 뺄지 묻는 함수 - 이름 목록으로는 못 주는 규칙(`.snapshot` 으로 시작) 용.
        self.exclude = exclude

        # 잠금을 둘로 나눈다. 하나로 두면 큐를 집는 스레드와 트리를 갱신하는
        # 스레드가 서로를 막는다.
        #
        # 그리고 **조건변수를 쓴다.** 예전에는 큐가 비면 5ms 자고 다시 잠금을
        # 잡는 폴링이었는데, 스레드가 늘수록 그 폴링만으로 초당 수천 번 잠금을
        # 다퉜다. 실측이 이를 드러냈다 - 한 프로세스 8스레드는 4스레드와 같은
        # 시간이었지만, 두 프로세스로 4스레드씩 돌리면 처리량이 2배였다.
        # 서버가 아니라 이쪽이 한계였다는 뜻이다.
        self._queue_lock = threading.Lock()
        self._cond = threading.Condition(self._queue_lock)
        self._tree_lock = threading.Lock()
        self._queue = deque()
        self._busy = 0
        self._deadline: Optional[float] = None
        self._stop = threading.Event()
        # 다 걸었다 (큐가 비고 아무도 일하지 않는다) - 안전장치로 서 있던 스레드도 나온다.
        self._finished = threading.Event()
        # 폴더를 읽고 있는 스레드마다 마지막으로 나아간 때 (`STUCK_SECONDS`). 쉬거나 기다리는 스레드는 없다.
        self._reading: dict = {}
        self._stuck = False
        # 결과를 내러 갔다 - 두고 온 스레드가 뒤늦게 답을 받아도 아무것도 고치지 않는다 (`_tree_lock` 안에서)
        self._closed = False
        self._error: Optional[BaseException] = None      # 폴더가 아니라 우리 탓인 오류 (메모리)
        self._side_noted = False

        self._root_node = _Node(path=self.root, depth=0, parent=None, kept=True)
        # **결과로 낼 깊이까지의** 노드. 결과를 낼 때 한 번 훑으면 되므로 목록이면
        # 충분하다 (경로를 키로 하는 사전은 노드 수만큼 해시 비용만 더한다).
        #
        # 예전에는 만난 노드를 전부 담았다. 그러면 깊이 제한 아래의 디렉터리도
        # 체크포인트가 끝날 때까지 살아 있다 - 재 보니 하나에 366바이트(경로 117자),
        # 100만 개면 350MiB 이고 계정을 병렬로 돌면 그 배수다. 깊은 노드는 여기에
        # 담지 않으면 합계를 부모로 올린 뒤(`_settle`) 아무도 붙잡지 않아 사라진다
        # (자식이 부모를 가리킬 뿐 부모는 자식을 모른다).
        self._kept: List[_Node] = [self._root_node]
        # 가장 깊이 읽은 디렉터리의 깊이 - 내는 깊이와 무관하게 센다 (진단이 쓴다).
        self._deepest = 0
        self._seen_inodes: Set[tuple] = set()

        self.file_count = 0
        self.dir_count = 0
        self.unreadable = 0
        # 못 읽은 것의 사유별 수와 보기 몇 개 (`partial_read`) - 드물어서 잠금으로 모은다.
        self._fail_lock = threading.Lock()
        self._fail_reasons: dict = {}
        self._fail_samples: List[tuple] = []
        self._fail_kinds: dict = {}
        # 위와 같은 것을 이름으로 (`left_out`) - 보기 다섯 곳으로는 "제외한 폴더가 무엇인가" 에 답하지 못한다.
        self._left = left_out.Noted(self.root)
        self._loose: Optional[tuple] = None
        self.hardlink_files = 0
        self.logical_bytes = 0
        # 지금까지 읽은 것 - 도는 동안 밖에서 들여다본다 (부하 시험의 '지금' 카드, `seen`).
        # 트리 잠금 안에서 디렉터리마다 더한다 - 끝에 합치는 `file_count` 와 따로.
        self._seen_files = 0
        self._kept_files = 0
        self._seen_dirs = 0
        self._seen_blocks = 0
        # 가장 큰 파일 후보. **최소 힙**이라 [0]이 가장 작은 것이고, 상한을
        # 넘으면 그것을 밀어낸다. 전체를 모아 정렬하면 파일 수만큼 메모리를
        # 쓰는데, 우리가 필요한 것은 상위 몇 개뿐이다.
        self._largest: List[tuple] = []
        # 바로 든 파일이 많은 폴더 후보 `(KB, 경로, 파일 수)` - 같은 최소 힙.
        self._largest_dirs: List[tuple] = []

    @property
    def kept_nodes(self) -> int:
        """지금 쥐고 있는 노드 수 (결과로 낼 깊이까지만이어야 한다)."""

        return len(self._kept)

    def seen(self) -> tuple:
        """`(파일 수, 디렉터리 수, KB)` - 지금까지 읽은 것. 도는 중에 다른 스레드가 불러도 된다."""

        with self._tree_lock:
            return self._seen_files, self._seen_dirs, self._seen_blocks * 512 // 1024

    def kept_files(self) -> int:
        """지금까지 본 파일 가운데 폴더 기억에서 꺼낸 것."""

        with self._tree_lock:
            return self._kept_files

    def parked(self) -> float:
        """지금까지 안전장치로 모두 선 시간 (초) - 아직 서 있으면 지금까지."""

        with self._hold_lock:
            since = self._parked_since
            return self.parked_seconds + (time.monotonic() - since if since is not None else 0.0)

    # -- 큐 -----------------------------------------------------------
    def _next(self) -> Optional[_Node]:
        """다음 디렉터리를 받는다. 더 없으면 None (그때가 순회의 끝).

        큐가 비었다고 바로 끝내지 않는다 - 다른 스레드가 처리 중인 디렉터리에서
        하위가 새로 나올 수 있기 때문이다. **아무도 일하지 않고 큐도 비었을
        때**만 진짜 끝이고, 그 사실을 확인하면 남은 스레드도 모두 깨워 내보낸다.

        `wait`에 시간 제한을 둔 것은 안전망이다 - 알림을 한 번 놓쳐도 영원히
        멈춰 있지 않는다.
        """

        with self._cond:
            while True:
                if self._stop.is_set():
                    return None
                if self._queue:
                    self._busy += 1
                    # **뒤에서 꺼낸다 (깊이 우선).** 앞에서 꺼내면 얕은 층부터 훑어서
                    # 가장 깊은 층을 다 볼 때까지 어떤 폴더도 끝나지 않는다 - 시간이
                    # 다 돼 끊기면 끝난 것이 거의 없어 그때까지 한 일이 버려졌다
                    # (재개 설계는 `du` 처럼 끝난 폴더가 남는다고 믿고 있다). 줄도
                    # 가장 넓은 층만큼 길어졌다. 뒤에서 꺼내면 하위 폴더를 하나씩
                    # 끝내 가고, 줄에는 지금 내려가는 길의 형제들만 선다.
                    return self._queue.pop()
                if self._busy == 0:
                    self._finished.set()
                    self._cond.notify_all()
                    return None
                self._cond.wait(timeout=WAIT_TIMEOUT_SECONDS)

    def _finish(self, children: List[_Node]) -> None:
        """스캔이 끝난 뒤 큐에 자식을 넣고 대기 중인 스레드를 깨운다."""

        with self._cond:
            self._queue.extend(children)
            self._busy -= 1
            self._cond.notify_all()

    def _wake_all(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def stop(self) -> None:
        """밖에서 멈춘다 - 스레드마다 지금 읽던 폴더를 버리고 나온다 (부하 시험의 '멈춤' · 단계 끝).

        시간이 다 된 것과 같은 길이라, 끝나지 않은 폴더는 결과에 들지 않는다. 큰 폴더는
        `STOP_ENTRY_MASK` 항목마다 보고 버린다."""

        self._stopped = True
        self._stop.set()
        self._wake_all()

    def _asked_to_stop(self) -> bool:
        """`STOP_CHECK_SECONDS` 마다 한 스레드만 `should_stop` 을 묻는다. 묻다 실패하면 '아니'."""

        if self._should_stop is None:
            return False
        now = time.monotonic()
        with self._ask_lock:
            if self._asked_at is not None and now - self._asked_at < STOP_CHECK_SECONDS:
                return False
            self._asked_at = now
        try:
            asked = bool(self._should_stop())
        except Exception:  # 중지 파일을 못 읽었다 - 다음 물음까지 걷는다
            logger.debug("걷는 중 '멈출까?' 묻기 실패: %s", self.root, exc_info=True)
            return False
        if asked:
            self._stopped = True
        return asked

    def _allowed_now(self) -> int:
        """지금 일해도 되는 스레드 수 - `HOLD_CHECK_SECONDS` 마다 한 스레드만 `hold` 를 묻는다."""

        now = time.monotonic()
        with self._hold_lock:
            if self._allowed is not None and self._held_at is not None \
                    and now - self._held_at < HOLD_CHECK_SECONDS:
                return self._allowed
            self._held_at = now
        try:
            allowed = int(self._hold())
        except Exception:  # 묻다 실패하면 막지 않는다 - 안전장치 때문에 스캔이 서면 안 된다
            logger.debug("걷는 중 '몇 스레드?' 묻기 실패: %s", self.root, exc_info=True)
            allowed = self.workers
        with self._hold_lock:
            self._allowed = allowed
            if allowed == 0 and self._parked_since is None:
                self._parked_since = now
            elif allowed != 0 and self._parked_since is not None:
                # 모두 선 동안은 폴더 예산을 쓰지 않았다 - 끝 시각을 그만큼 민다.
                waited = now - self._parked_since
                self.parked_seconds += waited
                if self._deadline is not None:
                    self._deadline += waited
                self._parked_since = None
        return allowed

    def _wait_turn(self, index: int) -> bool:
        """이 스레드(`index` 번째)가 일해도 되나 - 안 되면 될 때까지 선다. 멈춤 · 시간이면 False."""

        if self._hold is None:
            return True
        while True:
            allowed = self._allowed_now()
            if allowed == HOLD_GIVE_UP:
                return False
            if index < allowed:
                return True
            if (self._finished.is_set() or self._stop.is_set() or self._stopped or self._expired()
                    or self._asked_to_stop()):
                return False
            self._reading.pop(index, None)      # 쉬는 것은 붙들린 것이 아니다
            time.sleep(PARK_SECONDS)

    def _expired(self) -> bool:
        if self._deadline is None:
            return False
        with self._hold_lock:
            if self._parked_since is not None:
                return False      # 모두 서 있다 - 예산이 흐르지 않는다
        return time.monotonic() >= self._deadline

    # -- 완료 전파 ----------------------------------------------------
    def _settle(self, node: _Node) -> None:
        """이 디렉터리가 끝났으면 부모로 합계를 올린다 (`_tree_lock` 안에서 부를 것).

        부모도 그 때문에 끝날 수 있으므로 위로 이어서 전파한다. 재귀 대신
        반복문을 쓴다 - 깊은 트리에서 스택이 넘치면 순회가 통째로 죽는다.
        """

        current = node
        while current is not None:
            if not (current.scanned and current.pending_children == 0):
                return
            if current.complete:
                return
            current.complete = True
            if current.depth > self.max_depth and not current.kept and self._big_enough(current):
                current.kept = True
                self._kept.append(current)
            parent = current.parent
            if parent is None:
                return
            parent.blocks += current.blocks
            parent.files += current.files
            parent.reused += current.reused
            parent.cold_blocks += current.cold_blocks
            if current.newest > parent.newest:
                parent.newest = current.newest
            if current.owners:
                _merge_owners(parent, current.owners)
                if current.depth > 1:
                    current.owners = None   # 깊은 노드는 다시 읽을 일이 없다
            parent.pending_children -= 1
            current = parent

    # -- 작업자 -------------------------------------------------------
    def _scan_one(self, node: _Node, index: int = 0) -> tuple:
        """디렉터리 하나를 읽는다. `(파일 수, 디렉터리 수, 못 읽은 수, 자식들)`.

        **큐는 건드리지 않는다.** 큐 반납은 호출자가 `finally`에서 하므로,
        여기서 예외가 나도 `_busy` 가 새지 않는다 (새면 아무도 일하지 않는데
        `_busy > 0` 이라 순회가 영원히 안 끝난다).
        """

        children: List[_Node] = []
        blocks = 0
        files = 0
        newest = 0.0
        cold = 0
        cold_before = self._cold_before
        owners: dict = {}
        hardlinks: List[tuple] = []
        unreadable = 0
        # 정보를 못 읽은 파일 - 사유마다 수와 처음 하나의 이름. 규칙으로 뺀 폴더의 경로.
        failed_files: dict = {}
        skipped: List[str] = []
        # 이 디렉터리에서 본 이름 - 끝까지 읽은 뒤에만 넘긴다 (반쯤 읽은 목록은 없다).
        names: Optional[List[str]] = [] if self._names is not None else None
        verify = self._verify
        listed = False
        logical = 0
        # 큰 파일 후보는 스레드 지역으로 모았다가 아래에서 한 번에 넘긴다 -
        # 파일마다 잠금을 잡을 이유가 없다.
        big: List[tuple] = []
        # 검증 이름 규칙에 맞은 파일 `(이름, 바이트, 시각)` - 폴더를 다 읽고 나서 고른다.
        verify_seen: List[tuple] = []

        # 디렉터리 **자기 자신**이 차지하는 블록. `du` 는 이것을 센다.
        #
        # 빠뜨리고 있었다. 디렉터리를 만나면 자식 노드만 만들고 넘어갔기
        # 때문이다. 파일이 큰 트리에서는 티가 안 나지만, 디렉터리가 많으면
        # 그만큼 통째로 빠진다 - 실기에서 디렉터리 6만 개짜리 계정이 `du` 보다
        # 0.543% 작게 나왔고, 그 값이 두 번 다 소수점까지 같았다.
        #
        # 여기서 재면 루트를 포함해 **훑는 디렉터리마다 정확히 한 번** 세어진다.
        # 제외된 디렉터리(`.snapshot` 등)는 애초에 훑지 않으므로 세지 않는다 -
        # `du --exclude` 와 같은 결과다.
        own_dir_blocks = 0
        dir_info = None
        try:
            dir_info = os.stat(node.path, follow_symlinks=False)
            own_dir_blocks = disk_blocks(dir_info)
            blocks += own_dir_blocks
        except OSError:
            # 읽지 못한 것은 바로 아래 `scandir` 가 잡는다. 여기서 또 세면
            # 같은 실패가 두 번 계산된다.
            pass

        # 폴더 기억 (백업 계정) - 시각이 같으면 다시 읽지 않는다 (`dir_memo`).
        memo = self._memo if dir_info is not None else None
        kept = None
        if memo is not None:
            try:
                kept = memo.reuse(node.path, dir_info, names is not None)
            except Exception:      # 기억이 이상하면 읽는다
                self._note_side("폴더 기억", node.path)
                memo = None
        # 다시 읽는 폴더를 기억에 넘길 것 - 하위 폴더 이름(빼기 전), 날마다의 블록, 파일 이름.
        subdir_names: Optional[List[str]] = [] if memo is not None and kept is None else None
        days: Optional[dict] = {} if subdir_names is not None else None
        file_names: Optional[List[str]] = [] if subdir_names is not None and names is not None else None
        if kept is not None:
            for name in kept.subdirs:
                child_path = os.path.join(node.path, name)
                if name in self.exclude_names or (self.exclude is not None and self.exclude(name)):
                    skipped.append(child_path)
                    continue
                if names is not None:
                    names.append(name_line(child_path, True))
                children.append(_Node(
                    path=child_path, depth=node.depth + 1, parent=node,
                    in_run=node.in_run or workflow.is_run_dir(name),
                ))
            if names is not None:
                for name in kept.names or ():
                    names.append(name_line(os.path.join(node.path, name), False))
            blocks += kept.blocks
            logical += kept.logical
            files += kept.files
            newest = kept.newest
            cold += kept.cold_blocks(cold_before)
            for uid, (block_count, count) in kept.owners.items():
                owners[uid] = [block_count, count]
            big.extend((kb, os.path.join(node.path, name)) for kb, name in kept.big)
            verify_seen.extend(tuple(item) for item in kept.verify)

        try:
            # 기억을 쓴 폴더는 읽지 않는다 - 빈 목록을 돈다.
            with (nullcontext(()) if kept is not None else os.scandir(node.path)) as entries:
                for count, entry in enumerate(entries, 1):
                    if not count & STOP_ENTRY_MASK:
                        if self._stopped:
                            raise _Abandoned(node.path)
                        # 안전장치가 세웠으면 읽던 자리에서 선다 - 풀리면 이어 읽는다
                        if self._hold is not None and not self._wait_turn(index):
                            self._stop.set()
                            raise _Abandoned(node.path)
                        self._reading[index] = time.monotonic()
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if subdir_names is not None:
                                subdir_names.append(entry.name)
                            if entry.name in self.exclude_names or (
                                    self.exclude is not None and self.exclude(entry.name)):
                                skipped.append(entry.path)
                                continue
                            if names is not None:
                                names.append(name_line(entry.path, True))
                            children.append(_Node(
                                path=entry.path, depth=node.depth + 1, parent=node,
                                in_run=node.in_run or workflow.is_run_dir(entry.name),
                            ))
                            continue
                        info = entry.stat(follow_symlinks=False)
                    except (FileNotFoundError, NotADirectoryError):
                        # 나열과 stat 사이에 지워졌다. 밤에 도는 작업이 임시 파일을
                        # 만들고 지우는 트리에서는 늘 있는 일이고 권한 문제가 아니다 -
                        # 없어진 것은 세지 않는 것이 맞는 값이다. 예전에는 '읽지
                        # 못한 항목' 으로 세어, 그 경로가 "권한이 없는 폴더가 섞여
                        # 있다" 는 안내와 함께 '일부만 읽힘' 이 되었다.
                        continue
                    except OSError as exc:
                        unreadable += 1
                        reason = partial_read.reason_of(exc)
                        self._note_unreadable(entry.path, reason, partial_read.KIND_FILE)
                        failed_files.setdefault(reason, [0, entry.name])[0] += 1
                        continue
                    if names is not None:
                        names.append(name_line(entry.path, False))
                    if file_names is not None:
                        file_names.append(entry.name)
                    if verify is not None and verify.wanted(entry.name):
                        verify_seen.append((entry.name, info.st_size, info.st_mtime))
                    # 대부분의 파일은 nlink==1 이라 중복 검사 자체를 건너뛴다.
                    if info.st_nlink > 1:
                        hardlinks.append(
                            ((info.st_dev, info.st_ino), disk_blocks(info), info.st_size,
                             info.st_mtime, info.st_uid)
                        )
                        continue
                    file_blocks = disk_blocks(info)
                    blocks += file_blocks
                    logical += info.st_size
                    files += 1
                    if info.st_mtime > newest:
                        newest = info.st_mtime
                    if info.st_mtime < cold_before:
                        cold += file_blocks
                    if days is not None:
                        day = int(info.st_mtime // DAY)
                        days[day] = days.get(day, 0) + file_blocks
                    tally = owners.get(info.st_uid)
                    if tally is None:
                        owners[info.st_uid] = [file_blocks, 1]
                    else:
                        tally[0] += file_blocks
                        tally[1] += 1
                    if file_blocks >= _MIN_BLOCKS:
                        big.append((file_blocks * 512 // 1024, entry.path))
            listed = True
        except (FileNotFoundError, NotADirectoryError):
            # 큐에 넣은 뒤 디렉터리가 사라졌다 - 위와 같은 이유로 세지 않는다.
            # 다만 **시작한 경로 자체**가 없는 것은 잘못 준 경로일 수 있으므로 센다.
            if node.parent is None:
                unreadable += 1
                self._note_unreadable(node.path, partial_read.GONE, partial_read.KIND_DIR)
                self._note_closed(node.path, partial_read.GONE, dir_info)
        except OSError as exc:
            unreadable += 1
            self._note_unreadable(node.path, partial_read.reason_of(exc), partial_read.KIND_DIR)
            self._note_closed(node.path, partial_read.reason_of(exc), dir_info)

        if self._closed:
            raise _Abandoned(node.path)     # 우리를 두고 결과를 냈다 - 뒤늦은 답이다
        for path in skipped:
            self._left.add(left_out.Row(left_out.SNAPSHOT, path))
        if failed_files:
            # 폴더마다 한 줄 - 들어갈 권한(x)이 없는 폴더는 이름만 보이고 파일 정보는 하나도 안 나온다.
            reason, (_count, name) = max(failed_files.items(), key=lambda item: item[1][0])
            self._left.add(left_out.Row(
                left_out.FILE, node.path, reason, count=sum(count for count, _name in failed_files.values()),
                uid=getattr(dir_info, "st_uid", None), mode=getattr(dir_info, "st_mode", None), note=name))
        # 아래 셋은 덤이다 - 실패해도(NFS, 이상한 기억) 크기는 잰다.
        if memo is not None and subdir_names is not None and listed:
            from . import dir_memo

            try:
                memo.note(node.path, dir_info, dir_memo.Listing(
                    subdirs=subdir_names, blocks=blocks - own_dir_blocks, files=files, logical=logical,
                    newest=newest, days=days, owners={uid: list(tally) for uid, tally in owners.items()},
                    big=[(kb, os.path.basename(path)) for kb, path in big],
                    verify=list(verify_seen), names=file_names,
                ), memorable=not hardlinks and unreadable == 0)
            except Exception:
                self._note_side("폴더 기억", node.path)
        found = []
        if listed and verify_seen:
            try:
                found = verify.pick(node.path, verify_seen)
            except Exception:
                self._note_side("검증 파일 고르기", node.path)
        if listed and names:
            try:
                self._names.write(names)
            except Exception:
                self._note_side("이름 목록 쓰기", node.path)

        # 트리 갱신만 잠금 안에서 한다. 카운터는 스레드 지역으로 세고 끝에
        # 한 번만 합친다 - 디렉터리마다 잠금을 잡을 이유가 없다.
        with self._tree_lock:
            if self._closed:
                raise _Abandoned(node.path)
            for key, block_count, size, modified, uid in hardlinks:
                if key in self._seen_inodes:
                    continue
                self._seen_inodes.add(key)
                blocks += block_count
                logical += size
                files += 1
                if modified > newest:
                    newest = modified
                if modified < cold_before:
                    cold += block_count
                tally = owners.setdefault(uid, [0, 0])
                tally[0] += block_count
                tally[1] += 1
            self.hardlink_files += len(hardlinks)
            self.logical_bytes += logical
            self._seen_files += files
            if kept is not None:
                self._kept_files += kept.files
                node.reused += kept.files
            self._seen_dirs += 1
            self._seen_blocks += blocks
            for candidate in big:
                self._offer_large(candidate)
            if found:
                self._verify_hits.extend(found)
            # 바로 든 파일의 합 (폴더 자신의 블록은 뺀다 - 비어 있는 폴더가 들면 안 된다).
            if blocks - own_dir_blocks >= _MIN_DIR_BLOCKS:
                self._offer_dir(((blocks - own_dir_blocks) * 512 // 1024, node.path, files))

            if node.parent is None and listed:
                self._loose = (files, (blocks - own_dir_blocks) * 512 // 1024)
            node.blocks += blocks
            node.own_blocks = blocks
            node.files += files
            node.cold_blocks += cold
            if newest > node.newest:
                node.newest = newest
            if owners:
                _merge_owners(node, owners)
            node.pending_children += len(children)
            node.scanned = True
            if node.depth > self._deepest:
                self._deepest = node.depth
            if node.depth < self.max_depth or self._keeps_for_backup_match(node):
                for child in children:
                    child.kept = True
                self._kept.extend(children)
            else:
                # 깊이 제한 아래의 run - 작업 계정마다 run 이 나오는 깊이가 다르다. run 과
                # 그 조상을 남겨 대조와 트리가 끊기지 않게 한다. 지켜볼 이름도 같게.
                for child in children:
                    if ((child.in_run and not node.in_run)
                            or os.path.basename(child.path) in self.watch_names):
                        self._keep_chain(child)
            self._settle(node)

        return files, 1, unreadable, children

    def _big_enough(self, node: _Node) -> bool:
        """깊이 제한 아래라도 크기로 남기나 - 어디서나 `deep_min`, run 안에서는 `run_min`."""

        if self._deep_min_blocks is not None and node.blocks >= self._deep_min_blocks:
            return True
        return (node.in_run and self._run_min_blocks is not None
                and node.blocks >= self._run_min_blocks)

    @staticmethod
    def _is_task_run(node: Optional[_Node]) -> bool:
        """과제 run 폴더인가 - 이름에 `_run_` 이 있고 조상 중에 run 이 없다."""

        return (node is not None and node.in_run
                and (node.parent is None or not node.parent.in_run))

    def _keeps_for_backup_match(self, node: _Node) -> bool:
        """깊이 제한 아래라도 이 폴더의 자식을 남기나 - 백업 대조(`health`)가 쓰는 줄.

        대조는 `run/BACKUP` 이 있는지와 그 바로 아래 항목 이름을 본다. 그런데 run 은
        계정마다 깊이 3 에도, 6 에도 있어 기본 깊이에서는 둘 다 남지 않았고, 백업이 다 된
        run 도 'BACKUP 전' 으로 보였다. 남기는 것은 run 바로 아래와 그 `BACKUP` 바로
        아래뿐이다 - run 하나에 몇 줄이다. 백업 계정도 같은 모양이면 같은 줄이 남는다."""

        if not node.kept or node.depth < self.max_depth:
            return False
        if self._is_task_run(node):
            return True
        return (os.path.basename(node.path) == workflow.backup_dir_name()
                and self._is_task_run(node.parent))

    def _keep_chain(self, node: _Node) -> None:
        """이 폴더와 아직 안 남긴 조상들을 남긴다 (`_tree_lock` 안에서 부를 것).

        조상은 이 폴더가 끝나야 끝나므로 아직 합계를 올리지 않았다 - 지금 넣어도 된다."""

        current = node
        while current is not None and not current.kept:
            current.kept = True
            self._kept.append(current)
            current = current.parent

    def _offer_large(self, candidate: tuple) -> None:
        """큰 파일 후보 하나를 넣는다 (`_tree_lock` 안에서 부를 것).

        상한까지는 그냥 넣고, 넘으면 지금 가장 작은 것과만 견준다. 그래서
        파일이 몇 백만 개여도 비용이 일정하다."""

        if len(self._largest) < LARGEST_FILES_KEPT:
            heapq.heappush(self._largest, candidate)
        elif candidate[0] > self._largest[0][0]:
            heapq.heapreplace(self._largest, candidate)

    def _note_unreadable(self, path: str, reason: str, kind: str = "") -> None:
        """못 읽은 것 하나 - 사유와 종류(들어가지 못한 폴더 · 정보를 못 읽은 파일)를 세고, 보기는 몇 개만.

        예전에는 수만 셌다. 그러면 화면이 '일부만 읽음 1곳' 밖에 말하지 못해, 어느
        하위 폴더를 왜 못 읽었는지(권한 없음, NFS 핸들 끊김 …) 알 길이 없었다.
        폴더는 그 아래 전부를 잃으므로 보기 자리가 차면 파일 보기를 밀어낸다 (2026-12-16 "권한이 어디 없어서
        들어가질 못했는지 · 그래서 뭘 못 얻은 건지")."""

        with self._fail_lock:
            self._fail_reasons[reason] = self._fail_reasons.get(reason, 0) + 1
            self._fail_kinds[kind] = self._fail_kinds.get(kind, 0) + 1
            sample = (path, reason, kind)
            if len(self._fail_samples) < partial_read.SAMPLES:
                self._fail_samples.append(sample)
            elif kind == partial_read.KIND_DIR:
                for index, (_path, _reason, other) in enumerate(self._fail_samples):
                    if other != partial_read.KIND_DIR:
                        self._fail_samples[index] = sample
                        break

    def _note_closed(self, path: str, reason: str, info) -> None:
        """열지 못한 폴더 하나를 이름으로 (`left_out`) - 주인과 권한은 방금 한 stat 의 것 (그것도 못 했으면 모른다)."""

        self._left.add(left_out.Row(left_out.DIR, path, reason, uid=getattr(info, "st_uid", None),
                                    mode=getattr(info, "st_mode", None)))

    def _note_side(self, what: str, path: str) -> None:
        """덤 하나가 실패했다 - 걷기마다 처음 한 번만 까닭까지 (폴더마다면 로그가 넘친다)."""

        level = logging.DEBUG if self._side_noted else logging.WARNING
        self._side_noted = True
        logger.log(level, "%s 실패 (크기는 그대로 잽니다): %s", what, path, exc_info=True)

    def _leave_out(self, node: _Node, exc: Exception) -> None:
        """예상 못한 오류가 난 폴더 - 그 폴더 하나만 '못 읽음' 으로 치고 위 폴더는 끝낸다.

        예전에는 읽던 스레드가 죽어 그 위 폴더가 끝나지 않았고, 체크포인트가 통째로 '알 수 없는 오류' 였다."""

        logger.warning("폴더 하나를 읽다 예상 못한 오류 (그 폴더만 빼고 잽니다): %s", node.path, exc_info=True)
        self._note_unreadable(node.path, partial_read.reason_of(exc), partial_read.KIND_DIR)
        self._note_closed(node.path, partial_read.reason_of(exc), None)
        with self._tree_lock:
            if self._closed or node.complete:
                return
            node.pending_children = 0       # 자식은 줄에 넣지 못했다
            node.scanned = True
            self._settle(node)

    def _offer_dir(self, candidate: tuple) -> None:
        """바로 든 파일이 많은 폴더 후보 하나 (`_tree_lock` 안에서). `_offer_large` 와 같다."""

        if len(self._largest_dirs) < LARGEST_DIRS_KEPT:
            heapq.heappush(self._largest_dirs, candidate)
        elif candidate[0] > self._largest_dirs[0][0]:
            heapq.heapreplace(self._largest_dirs, candidate)

    def _worker(self, index: int = 0) -> None:
        files = dirs = unreadable = 0
        try:
            while True:
                if self._expired() or self._asked_to_stop() or not self._wait_turn(index):
                    if self._finished.is_set():
                        return     # 서 있는 동안 동료들이 다 걸었다
                    self._stop.set()
                    self._wake_all()   # 자고 있는 동료들도 내보낸다
                    return
                node = self._next()
                if node is None:
                    return
                children: List[_Node] = []
                self._reading[index] = time.monotonic()
                try:
                    found, scanned, failed, children = self._scan_one(node, index)
                    files += found
                    dirs += scanned
                    unreadable += failed
                except _Abandoned:
                    return     # 이 폴더는 끝나지 않았다 - 세지 않고 큐만 반납한다 (아래 finally)
                except MemoryError as exc:
                    self._error = exc      # 그 폴더의 탓이 아니다 - 이 걷기를 접고 나중에 다시 (`run`)
                    self.stop()
                    return
                except Exception as exc:
                    self._leave_out(node, exc)
                    dirs += 1
                    unreadable += 1
                finally:
                    self._reading.pop(index, None)
                    # 무슨 일이 있어도 큐를 반납한다. 안 하면 `_busy` 가 남아
                    # 순회가 끝나지 않는다.
                    self._finish(children)
        finally:
            # 지역으로 센 것을 끝에 한 번만 합친다.
            with self._tree_lock:
                self.file_count += files
                self.dir_count += dirs
                self.unreadable += unreadable

    # -- 실행 ---------------------------------------------------------
    def run(self) -> WalkOutcome:
        if self.timeout_seconds is not None:
            self._deadline = time.monotonic() + self.timeout_seconds
        # 첫 물음은 `STOP_CHECK_SECONDS` 뒤 - 그 안에 끝나는 폴더는 묻지 않는다
        self._asked_at = time.monotonic()

        with self._cond:
            self._queue.append(self._root_node)

        # 하나로 걸을 때도 스레드에 맡긴다 - 답 없는 저장소에 붙들려도 여기서 두고 나올 수 있게.
        threads = []
        for index in range(self.workers):
            thread = threading.Thread(target=self._worker, args=(index,), name=f"smvwp-walk-{index}", daemon=True)
            try:
                thread.start()
            except RuntimeError as exc:      # can't start new thread - 띄운 만큼으로 걷는다
                logger.warning("걷는 스레드를 %d개까지만 띄웠습니다 (%d개를 바랐음): %s", index, self.workers, exc)
                break
            threads.append(thread)
        if threads:
            try:
                self._wait_for(threads)
            except BaseException:       # Ctrl+C - 두고 가는 스레드가 계속 걷지 않게
                self.stop()
                raise
        else:
            self._worker()
        if self._error is not None:
            raise self._error
        with self._tree_lock:
            self._closed = True
            return self._build_outcome()

    def _wait_for(self, threads: List[threading.Thread]) -> None:
        """걷는 스레드들이 나오기를 기다린다. 답 없는 저장소에 붙들린 것만 남았으면 두고 나온다 (`STUCK_SECONDS`).

        끝낼 때가 됐는지는 여기서도 본다 - 걷는 스레드가 모두 붙들렸거나 할 일을 기다리고 있으면 볼 스레드가 없다."""

        while True:
            alive = [thread for thread in threads if thread.is_alive()]
            if not alive:
                return
            alive[0].join(timeout=WATCH_SECONDS)
            if not alive[0].is_alive():
                continue
            ending = self._stop.is_set() or self._expired() or self._asked_to_stop()
            if ending:
                self._stop.set()
                self._wake_all()
                left = sum(thread.is_alive() for thread in threads)
            else:
                with self._cond:
                    left = self._busy + len(self._queue)      # 아직 읽을 것이 있거나 안전장치로 쉬는 스레드가 있으면 더 크다
            now = time.monotonic()
            held = sum(now - since >= STUCK_SECONDS for since in list(self._reading.values()))
            if held and held >= left:
                self._stuck = True
                logger.warning("저장소가 %.0f초 넘게 답하지 않아 걷던 스레드 %d개를 두고 나옵니다: %s",
                               STUCK_SECONDS, held, self.root)
                self._stop.set()
                self._wake_all()
                return

    def _build_outcome(self) -> WalkOutcome:
        """완료된 디렉터리만 `du -k --max-depth=N` 모양으로 낸다."""

        entries = []
        details = {}
        for node in self._kept:
            if not node.complete:
                continue
            entries.append((node.path, node.blocks * 512 // 1024))
            details[node.path] = {
                "files": node.files,
                "newest": node.newest or None,
                "cold_kb": node.cold_blocks * 512 // 1024,
                "own_kb": node.own_blocks * 512 // 1024,
                # 기억을 쓰는 계정(백업)만 - 프로젝트의 수백만 줄에 0 을 적지 않는다
                "kept_files": node.reused if self._memo is not None else None,
            }
        entries.sort(key=lambda item: item[0])

        root = self._root_node
        deepest = self._deepest
        # 주인별 몫 - 측정 단위로 내는 것의 것만 (루트가 끝났으면 루트, 아니면 끝난 바로
        # 아래 폴더들). `save_tree_entries` 가 단위를 정하는 규칙과 같다.
        units = [root] if root.complete else [
            node for node in self._kept if node.depth == 1 and node.complete
        ]
        owners: dict = {}
        for node in units:
            for uid, (block_count, count) in (node.owners or {}).items():
                tally = owners.setdefault(uid, [0, 0])
                tally[0] += block_count
                tally[1] += count
        return WalkOutcome(
            owners={uid: (block_count * 512 // 1024, count)
                    for uid, (block_count, count) in owners.items()},
            entries=entries,
            root_size_kb=(root.blocks * 512 // 1024) if root.complete else None,
            completed=root.complete,
            timed_out=self._stop.is_set() and not root.complete,
            stopped=self._stopped and not root.complete,
            stuck=self._stuck,
            partial=self.unreadable > 0,
            # 첫 줄은 예전과 같고, 사유별 수와 보기 경로가 뒤따른다 (`partial_read`).
            error_message=partial_read.walker_message(
                self.unreadable, self._fail_reasons, self._fail_samples, self._fail_kinds),
            file_count=self.file_count,
            dir_count=self.dir_count,
            kept_files=self._kept_files,
            measured_files=sum(node.files for node in units),
            parked_seconds=self.parked(),
            unreadable=self.unreadable,
            largest_files=sorted(self._largest, reverse=True),
            largest_dirs=sorted(self._largest_dirs, reverse=True),
            verify_files=_newest(self._verify_hits),
            hardlink_files=self.hardlink_files,
            logical_bytes=self.logical_bytes,
            max_depth_seen=deepest,
            details=details,
            left_out=self._left.rows(None if root.complete else [node.path for node in units]),
            loose=self._loose,
        )


def walk_tree(
    path: str,
    timeout_seconds: Optional[float] = None,
    max_depth: int = 3,
    workers: int = 4,
    exclude_names: Optional[Set[str]] = None,
    cold_days: int = 180,
    deep_min_kb: Optional[int] = None,
    run_min_kb: Optional[int] = None,
    watch_names: Optional[Set[str]] = None,
    names=None,
    exclude: Optional[Callable[[str], bool]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    verify=None,
    memo=None,
    hold: Optional[Callable[[], int]] = None,
    begun: Optional[Callable[["ParallelWalker"], None]] = None,
) -> WalkOutcome:
    """`du -k --max-depth=N` 자리에 그대로 쓸 수 있는 순회. `names` 가 있으면 본 이름도 넘긴다.

    `exclude_names` 는 이름이 꼭 그것인 폴더를, `exclude` 는 이름을 받아 참이면 그 폴더를
    훑지 않는다 (스냅샷 - `snapshots.is_snapshot_dir`). `begun` 은 걷기 전에 그 순회를 받는다 (도는 중에
    `seen` 을 물을 수 있게)."""

    walk = ParallelWalker(
        path,
        max_depth=max_depth,
        workers=workers,
        timeout_seconds=timeout_seconds,
        exclude_names=exclude_names,
        cold_days=cold_days,
        deep_min_kb=deep_min_kb,
        run_min_kb=run_min_kb,
        watch_names=watch_names,
        names=names,
        exclude=exclude,
        should_stop=should_stop,
        verify=verify,
        memo=memo,
        hold=hold,
    )
    if begun is not None:
        begun(walk)
    return walk.run()
