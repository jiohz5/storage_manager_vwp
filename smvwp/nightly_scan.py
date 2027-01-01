"""야간 상세 스캔 오케스트레이터 - 계정을 돌아가며(공정성) 처리하고,
시간창/안전 중지/잠금을 모두 여기서 조율한다.

DESIGN.md 1부 7절이 요구하는 안전장치들을 한 곳에 모았다:
- "한 계정이 느려도 다른 계정 보고가 막히지 않는다" -> 계정 하나가 밤을 다
  써도(=deadline 도달) 그 계정 체크포인트에 정확히 표시해 두고 조용히
  멈춘다. 예외를 밖으로 던지지 않는다.
- "여러 계정의 상세 작업은 동시에 두 개 이상 돌리지 않고 직렬 처리" ->
  `scan_lock`으로 전체 실행 자체를 하나만 허용하고, **기본값에서는** 계정도
  한 번에 하나씩만 처리한다.
- "특정 계정이 계속 뒤로 밀리지 않게 공정성 확보" -> `_fair_order` 가 하다 만
  계정, 한 번도 못 끝낸 계정, 오래전에 끝낸 계정 순으로 세운다.
- 06:00에는 "완료된 체크포인트를 남기고 paused로 종료" -> `status`가
  completed/paused/stopped/error로 구분되어 강제 종료와 다르다는 게 남는다.

## 병렬 실행 - 갈래마다 계정 하나, 빈 갈래가 다음 계정을 집는다

`nightly_parallel_accounts` / `weekend_parallel_accounts`, 그리고 `--parallel N`
은 **동시에 도는 갈래 수의 상한**이다. 계정은 차례대로 한 줄로 서고 (`scan_order`),
빈 갈래가 도는 계정이 가장 적은 볼륨의 계정부터 집는다 (`lane_queue`). 다른 볼륨을
먼저 함께 도는 까닭은 실측이다:

    같은 폴더를 쪼갬: 동시 4 -> 36.0초 / 8 -> 35.7초 / 16 -> 37.1초 (안 줄어든다)
    다른 볼륨 둘: 각각 36초로 처리량이 배가 된다

한 볼륨에는 밤 · 주말 · 공휴일이면 `night_volume_accounts` 개까지, 평일 낮은 하나씩이다
(`night_per_volume`). 판 .23.3 까지는 계정을 갈래마다 미리 나눠 두어, 큰 계정 뒤에 선 계정은
다른 갈래가 놀아도 '차례 전에 끝남' 이 됐다 (2026-12-24).

평일 밤과 주말 밤은 지금 같은 값을 쓴다 - 야간 결재가 없는 한 어느 쪽이든
사람이 없기 때문이다. 구분 자체는 남겨 두었다: "주말 밤"은 날짜가 아니라
**끝나는 아침**으로 정하므로 금요일 밤은 주말, 일요일 밤은 평일이다. 이유는
`scan_window.ends_on_weekend` 참고.

어느 경로로 돌았든 리소스 시계열(`scan_load_samples`)과 함께 **실제로** 동시에
돈 갈래 수를 기록한다 - 설정한 상한이 아니라 실측치여야 나중에 "동시 N일 때
부하가 이랬다"를 옳게 읽는다.
"""

from __future__ import annotations

import concurrent.futures
import itertools
import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Collection, Dict, List, NamedTuple, Optional, Sequence, Set

from . import (
    answers,
    config as config_module,
    detail_scan,
    dir_memo,
    feedback,
    health,
    left_out,
    loadguard,
    loadtest,
    loadtest_mark,
    loadwatch,
    lane_queue,
    lock_log,
    night_view,
    notable,
    notifications,
    partial_read,
    paths,
    raw_names,
    reports,
    loadstat,
    servermon,
    run_ledger,
    scan_lock,
    scan_now,
    scan_order,
    scan_store,
    scan_window,
    search_index,
    verify_files,
    workflow,
    sqlite_db,
    store,
    tiers,
)

# 읽기 모델(스캔 상태·요약)은 `scan_status` 로 옮겼다. 예전 이름으로 부르는 곳(창·CLI·
# 시험)이 그대로 돌게 여기서 다시 내보낸다. **바꿔치기(patch)는 `smvwp.scan_status` 의
# 이름에 해야** 그 모듈 안의 호출이 따라온다.
from .scan_status import (
    OWNERS_SHOWN,
    PASS_PREVIOUS_KEY,
    PASS_STARTED_KEY,
    SUMMARY_FORMAT,
    AccountScanSnapshot,
    StatusSnapshot,
    _settled_parts,
    _stored_summary,
    _summary_key,
    get_status_snapshot,
    outdated_summaries,
    save_summaries,
    save_summary,
)

__reexported__ = (
    OWNERS_SHOWN, PASS_PREVIOUS_KEY, PASS_STARTED_KEY, SUMMARY_FORMAT, AccountScanSnapshot,
    StatusSnapshot, _settled_parts, _stored_summary, _summary_key, get_status_snapshot,
    outdated_summaries, save_summaries, save_summary,
)

logger = logging.getLogger(__name__)

STATUS_COMPLETED = "completed"
STATUS_PAUSED = "paused"
STATUS_STOPPED = "stopped"
STATUS_ERROR = "error"
STATUS_NOT_STARTED = "not_started"  # 시간창 밖이거나 이미 잠겨 있어 아예 시작 못 함


@dataclass
class AccountOutcome:
    account_id: str
    account_name: str
    baseline_status: str  # 'done' | 'interrupted'
    baseline_generation: int
    # 이름 목록을 켠 계정이 이 실행에서 바퀴를 끝냈을 때만. 'skipped' | 'done' | 'error'
    # (`search_index.merge` - 이름은 크기 순회가 체크포인트마다 이미 남겼다).
    search_status: str = "skipped"
    search_entries: int = 0
    busy: bool = False   # 스캔 DB 가 잠겨 못 끝냄 - 이 실행에서 다시 (`_run_lanes` · `_again_after_lock`)
    stuck: bool = False  # 시간창이 끝나고도 갈래가 안 돌아와 놓았다 (`_run_lanes` - 답 없는 저장소)


@dataclass
class RunSummary:
    started: bool
    status: str
    run_id: Optional[str] = None
    reason: Optional[str] = None
    accounts: List[AccountOutcome] = field(default_factory=list)
    # 이 실행이 **실제로** 몇 갈래를 동시에 돌렸는가 (1 = 직렬). 설정한
    # 상한이 아니라 실측치다 - 계정이 전부 한 볼륨에 있으면 상한이 4여도
    # 1이 된다. 부하 시계열을 읽을 때 가장 먼저 필요한 조건이라 요약에도
    # 싣는다.
    parallel_accounts: int = 1
    # 그 값이 주말 밤이라서 정해졌는가. 숫자만 보면 "왜 오늘은 3이지"를 알 수
    # 없어 설정이 잘못된 줄 안다.
    weekend_night: bool = False
    # 낮 방식으로 돌았나.
    daytime: bool = False
    # 사람이 고른 계정 수 (`only`) - 평소 실행이면 0.
    picked: int = 0
    # 부하 안전장치 (`loadguard`) - 몇 번 멈췄나 · 몇 초 쉬었나 · 몇 번 낮췄나 · 가장 낮게 (`4x8`) · 처음 세기.
    # 안전장치를 세우지 않은 실행(밤에 끔)이면 `guard_top` 이 "".
    guard_holds: int = 0
    guard_held_seconds: float = 0.0
    guard_steps_down: int = 0
    guard_lowest: str = ""
    guard_top: str = ""


# 스캔 시작 전 기준값을 잡을 때 두 번 재는 사이의 간격. CPU 사용률은 두 시점의
# 차이로만 구할 수 있어 최소한의 대기가 필요하다. 테스트는 이 값을 0으로 낮춰
# 부른다 (모듈 상수로 둔 것은 그래서다).
BASELINE_WARMUP_SECONDS = 1.0


def _new_guard_meter(account_paths):
    """안전장치가 10초마다 읽는 것 - 부하 시험과 같은 `loadtest.Meter` (계정 마운트만). 시험이 바꿔 낀다."""

    return loadtest.Meter(account_paths)

# 잠금이 이미 잡혀 있을 때 얼마나 기다렸다 포기하는가.
#
# **기다리는 것은 cron 경로뿐이다** (`run_nightly_scan` 의 기본값은 0). GUI 에서
# 버튼을 누른 사람은 20분을 기다리는 것이 아니라 "이미 실행 중"이라는 답을
# 즉시 들어야 한다. 기다림이 필요한 쪽은 밤을 놓치면 안 되는 cron 뿐이다.
#
# 낮에 사람이 눌러 둔 스캔이 22:00 에 아직 돌고 있을 수 있다. 그것은 야간 창이
# 열린 것을 보고 스스로 물러나지만, 즉시는 아니다 - 재고 있던 디렉터리 하나를
# 마저 끝내고 멈추므로 최대 `detail_task_timeout_seconds`(기본 15분)가 걸린다.
# 그보다 넉넉히 기다려야 그날 밤을 잃지 않는다.
#
# 기다리는 동안 하는 일은 없다. 잠금 파일을 몇 번 들여다보는 것이 전부다.
DEFAULT_LOCK_WAIT_SECONDS = 20 * 60
LOCK_POLL_SECONDS = 20.0


class _ActiveCounter:
    """지금 몇 개 계정이 동시에 돌고 있는지 세는 카운터.

    리소스 표본에 이 값을 같이 남겨야 나중에 시계열을 읽을 수 있다 - 부하가
    튄 구간이 계정 하나 때문인지 여섯 개가 겹친 탓인지는 이 숫자 없이는
    구분되지 않는다."""

    def __init__(self):
        self._count = 0
        self._lock = threading.Lock()

    def __call__(self) -> int:
        with self._lock:
            return self._count

    def enter(self) -> None:
        with self._lock:
            self._count += 1

    def leave(self) -> None:
        with self._lock:
            self._count = max(0, self._count - 1)


class _CheckpointDispatcher:
    """대기 중인 체크포인트를 작업자들에게 겹치지 않게 나눠 준다.

    ## 왜 이게 필요한가 - `du`는 혼자서는 NFS를 못 채운다

    반입 대상이 NFS라 병목은 파일 하나당 `getattr` RPC 왕복이다. `du`는
    디렉터리를 한 줄로 걷기 때문에 **언제나 요청이 하나만** 떠 있고, 실기의
    RPC 슬롯 상한 128 중 1개만 쓴다.

    실측이 이를 확인해 준다 - 같은 트리에서 병렬 walker(`gdu`)가 `du`보다
    **4배 빨랐다.** 서버가 아니라 우리 요청 방식이 병목이라는 뜻이다.

    그런데 `gdu`로 갈아탈 수는 없다. 트리를 메모리에 다 만든 뒤 내보내므로
    시간 초과 시 부분 결과가 통째로 사라지고, 그러면 재개 설계가 무너진다
    (`detail_scan.process_one_checkpoint` 참고). 대신 **이미 쪼개 둔 체크포인트
    여러 개를 동시에 `du`로 돌린다** - 같은 동시성을 얻으면서 `du`의 점진적
    출력은 그대로 유지된다.

    ## DB에 상태를 추가하지 않는다

    배정 정보는 이 프로세스 메모리에만 둔다. DESIGN.md 1부 7절이 체크포인트에
    'running' 상태를 만들지 않기로 한 것을 지키기 위해서다 - 중간 상태가 있으면
    프로세스가 죽었을 때 되돌리는 복구 로직이 필요해진다. 여기서는 죽으면 이
    집합도 함께 사라지고 DB에는 pending만 남으므로, 다음 실행이 아무 조치 없이
    이어받는다.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._claimed = set()
        # 스캔 DB 가 잠겨 못 넣은 것 - 맨 뒤로 미룸 (`put_back`) / 이 실행에서는 놓음 (`give_up`).
        # 둘 다 DB 에는 그대로 pending 이다 (다음 실행이 잇는다).
        self._later = set()
        self._given_up = set()
        self._put_backs: Dict[int, int] = {}
        # 재다 오류가 나 이 실행에서는 더 집지 않는 것 (`_Troubled`) - DB 에는 아직 pending 이다.
        self._aside = set()

    def claim(self, conn, account_id: str, kind: str, generation: int):
        """다음 체크포인트를 잡는다. 남은 것이 없으면 None. 미뤄 둔 것은 다른 것이 다 나간 뒤에."""

        with self._lock:
            never = self._claimed | self._given_up | self._aside
            row = scan_store.next_pending(conn, account_id, kind, generation, exclude_ids=never | self._later)
            if row is None and self._later:
                row = scan_store.next_pending(conn, account_id, kind, generation, exclude_ids=never)
                if row is not None:
                    self._later.discard(row["id"])
            if row is not None:
                self._claimed.add(row["id"])
            return row

    def put_back(self, checkpoint_id) -> bool:
        """잠겨 못 넣은 것을 맨 뒤로 - 정해 둔 번(`BUSY_PUT_BACKS`)을 넘으면 놓고 False."""

        with self._lock:
            count = self._put_backs.get(checkpoint_id, 0)
            if count >= BUSY_PUT_BACKS:
                self._given_up.add(checkpoint_id)
                return False
            self._put_backs[checkpoint_id] = count + 1
            self._later.add(checkpoint_id)
            return True

    def later(self, checkpoint_id) -> None:
        with self._lock:
            self._later.add(checkpoint_id)

    def set_aside(self, checkpoint_id) -> None:
        with self._lock:
            self._aside.add(checkpoint_id)

    def given_up(self) -> int:
        with self._lock:
            return len(self._given_up)

    def release(self, checkpoint_id) -> None:
        with self._lock:
            self._claimed.discard(checkpoint_id)

    def busy(self) -> int:
        with self._lock:
            return len(self._claimed)


# 다시 해도 똑같이 나는 오류 - 넣을 수 없는 값 · 우리 코드의 잘못, 두 번 물어도 답 없는 저장소. 나머지(메모리 ·
# 스레드 · 저장소)는 다음 밤에는 될 수 있다 (`_Troubled`).
_SURE_ERRORS = (ValueError, TypeError, ArithmeticError, LookupError, AttributeError, AssertionError, RecursionError,
                sqlite3.InterfaceError, sqlite3.DataError, sqlite3.IntegrityError, sqlite3.ProgrammingError,
                answers.NoAnswer)


class _Troubled:
    """재다 오류가 난 폴더 - 그 폴더의 일로 끝낸다.

    예전에는 폴더 하나에서 예상 못한 오류가 나면 그 계정이 거기서 섰다. 줄의 앞자리라 밤마다 같은 자리에서 섰고, 나머지
    폴더는 재지도 못한 채 바퀴가 영영 끝나지 않았다 (2026-12-26 점검).

    - 첫 번은 맨 뒤로 미뤄 한 번 더 (`AGAIN`). 까닭은 대기 줄에 적어 다음 밤에도 맨 뒤에 간다.
    - 또 나면 바로 아래 폴더로 쪼갠다 (`SPLIT`, 시간 초과와 같은 길) - 큰 폴더를 통째로 잃지 않고 탈난 곳만 남는다.
    - 더 쪼갤 것이 없으면: 다시 해도 똑같을 오류(`_SURE_ERRORS`)거나 세 번째 실행이면 '못 잼' 으로 적고 바퀴를 끝낸다
      (`close`), 아니면 대기로 두고 다음 밤에.
    - 처음 하는 것이 `STREAK` 개 이어서 오류면 폴더가 아니라 우리 쪽이 고장난 것이다 - 이 계정은 거기서 멈춘다. 못 잰
      것이 잰 것보다 많거나 `BAD_MAX` 개를 넘어도 바퀴를 끝내지 않는다 (지난 바퀴의 값이 지워지지 않게)."""

    AGAIN, SPLIT, ASIDE, HOPELESS = "again", "split", "aside", "hopeless"
    STREAK = 5
    SPLITS_MAX = 20
    BAD_MAX = 10
    GIVE_UP_RUNS = 3

    def __init__(self, run_id: str = ""):
        self._run_id = run_id or ""
        self._lock = threading.Lock()
        self._tries: Dict[int, int] = {}       # 이번에 재며 오류가 난 번
        self._before: Dict[int, int] = {}      # 이 실행 전에 오류가 난 실행의 수
        self._streak = 0
        self._splits = 0
        self.bad: Dict[int, str] = {}      # 못 잼으로 적을 것 {id: 까닭}
        self.waiting = 0                   # 이 실행에서 끝내 못 해 대기로 둔 것

    def fine(self) -> None:
        with self._lock:
            self._streak = 0

    def failed(self, conn, checkpoint, exc: BaseException) -> str:
        """`checkpoint` 를 재다 `exc` 가 났다 - 어떻게 할지."""

        number = checkpoint["id"]
        sure = isinstance(exc, _SURE_ERRORS)
        why = f"{feedback.exception_code(exc)} {type(exc).__name__}: {exc}"[:200]
        with self._lock:
            tries = self._tries[number] = self._tries.get(number, 0) + 1
            first = tries == 1
            if first:
                self._streak += 1
                self._before[number] = scan_store.failed_before(checkpoint, self._run_id)
            before = self._before[number]
            hopeless = self._streak >= self.STREAK
        if first:
            self._keep_why(conn, number, before + 1, why)
        if hopeless:
            return self.HOPELESS
        if first and not (before and sure):
            return self.AGAIN
        if self._split(conn, checkpoint):
            return self.SPLIT
        with self._lock:
            if sure or before + 1 >= self.GIVE_UP_RUNS:
                self.bad[number] = why
            else:
                self.waiting += 1
        return self.ASIDE

    def _keep_why(self, conn, number: int, count: int, why: str) -> None:
        try:
            sqlite_db.retry_busy(conn, lambda: scan_store.note_failure(conn, number, count, why, self._run_id),
                                 waits=JOURNAL_RETRY_WAITS)
        except Exception:      # 못 적으면 다음 밤에 한 번 더 앞에서 해 볼 뿐이다
            logger.warning("폴더의 까닭을 적지 못했습니다", exc_info=True)

    def _split(self, conn, checkpoint) -> bool:
        with self._lock:
            if self._splits >= self.SPLITS_MAX:
                return False
            self._splits += 1
        path = raw_names.real(checkpoint["path"])
        try:
            children = answers.listed(path, lambda: detail_scan.list_immediate_subdirs(path),
                                      detail_scan.LISTING_SECONDS)
        except answers.NoAnswer:
            return False
        if not children:
            return False

        def write() -> None:
            scan_store.mark_split(conn, checkpoint["id"], commit=False)
            scan_store.insert_children(conn, checkpoint, children)

        try:
            sqlite_db.retry_busy(conn, write)
        except sqlite3.Error:
            logger.warning("탈난 폴더를 쪼개지 못했습니다: %s", checkpoint["path"], exc_info=True)
            return False
        return True

    def close(self, conn, account_id: str, kind: str, generation: int) -> bool:
        """다른 것이 다 끝났다 - 못 잰 것을 '못 잼' 으로 적는다. 너무 많으면 적지 않고 False."""

        if not self.bad:
            return True
        measured = scan_store.checkpoint_progress(conn, account_id, kind, generation)["done"]
        if len(self.bad) > min(self.BAD_MAX, measured):
            return False
        for number, why in self.bad.items():
            sqlite_db.retry_busy(conn, lambda: scan_store.mark_error(conn, number, why))
        return True


def _drain_checkpoints(
    data_dir: Path,
    account: config_module.Account,
    kind: str,
    generation: int,
    workers: int,
    handle,
    should_stop,
    deadline_reached,
    load,
    run_id,
) -> bool:
    """이 계정의 대기 체크포인트를 작업자 `workers`개로 비운다.

    끝까지 비웠으면 `DRAIN_DONE` (재다 오류가 난 폴더 몇은 '못 잼' 으로 적고 - `_Troubled`),
    중지·시간창으로 멈췄으면 `DRAIN_INTERRUPTED`, 오류로 못 비웠으면 `DRAIN_FAILED`.

    `handle(conn, checkpoint)`가 체크포인트 하나를 처리한다 (크기 측정).
    """

    dispatcher = _CheckpointDispatcher()
    troubled = _Troubled(run_id)
    interrupted = threading.Event()
    failed = threading.Event()
    hopeless = threading.Event()

    def note(exc: BaseException, path: str) -> None:
        # 까닭은 밤 기록에 (`run_accounts.NOTE_CHECKPOINT` - 화면의 '오류' 옆, 오류 보고)
        detail_scan.clock_add(account.account_id,
                              note=_note(scan_store.run_accounts.NOTE_CHECKPOINT, exc, path))

    def worker():
        with scan_store.patient_session(data_dir) as conn:
            while True:
                if should_stop() or deadline_reached():
                    interrupted.set()
                    return
                if hopeless.is_set():
                    return
                if dispatcher.given_up() >= BUSY_GIVE_UPS:
                    # 잠김이 가시지 않는다 - 더 걸어 봐야 넣지 못한다 (NFS 에 헛걸음만).
                    return
                checkpoint = dispatcher.claim(conn, account.account_id, kind, generation)
                if checkpoint is None:
                    # 큐가 잠깐 비었다고 끝난 것이 아니다. 다른 작업자가 붙잡고
                    # 있는 체크포인트가 시간 초과로 **분할되면 자식이 새로
                    # 들어온다.** 아무도 일하고 있지 않을 때만 진짜 끝이다.
                    if dispatcher.busy() == 0:
                        return
                    time.sleep(0.2)
                    continue
                # "지금 이 경로"는 작업자가 하나일 때만 적는다.
                #
                # 여럿이면 값이 애초에 뜻을 잃는다 - 넷이 동시에 도는데 그중
                # 마지막에 쓴 하나만 남으니 화면이 "하나씩 돈다"고 오해하게
                # 만든다. 게다가 이 UPDATE는 체크포인트마다 commit을 부르는데,
                # 데이터 디렉터리가 NFS면 그 하나가 저널 파일 왕복이라
                # 작업자 수만큼 쓰기 경합이 늘어난다. 표시용 정보를 위해
                # 스캔을 느리게 만들 이유가 없다.
                #
                # 볼륨 여럿이 함께 돌아도 같다 - 갈래마다 같은 실행 행 한 칸을 고쳐 써서 마지막
                # 하나만 남고, 갈래 수만큼 쓰기 잠금을 더 잡는다 (2026-12-08 실기 W-E1X23-P9V9X,
                # 그 칸 하나를 고치느라 10초 넘게 쥠). 여럿일 때 어디를 - 는 `scan_now` 판이 맡는다.
                if run_id and workers <= 1 and _one_lane():
                    _show_target(conn, run_id, account.account_id, kind, checkpoint["path"])
                # 여럿이어도 '지금 어디' 는 메모리 판에 (`scan_now` - 몇 초마다 작은 파일로).
                scan_now.BOARD.working(account.account_id, account.name, checkpoint["path"])
                path = checkpoint["path"]
                try:
                    handle(conn, checkpoint)
                    troubled.fine()
                except Exception as exc:
                    sqlite_db.let_go(conn)
                    if sqlite_db.passes(exc):
                        # 잰 것을 넣다 스캔 DB 가 (넣기의 다시 하기 `detail_scan.SAVE_RETRY_WAITS` 를 다
                        # 써도) 잠겨 있었다. 그 하나 때문에 계정의 밤을 멈추지 않는다 - 대기로 두고 다른
                        # 것을 다 한 뒤 다시 (2026-12-21 실기 `E-DXHK6-NWBJ2-OE`, 프로젝트 계정들이
                        # '오류' 로 그 밤을 잃음). 다시 해도 안 되던 것은 이 실행에서 놓는다 - 대기로 남아 다음
                        # 실행이 잇고, 다른 작업자는 남은 것을 계속 한다.
                        back = dispatcher.put_back(checkpoint["id"])
                        if sqlite_db.is_busy(exc):
                            lock_log.write(data_dir, lock_log.LATER if back else lock_log.SKIP,
                                           account=account.name, path=path)
                        if back:
                            logger.warning("스캔 DB 에 넣지 못했습니다 (%s) - 대기로 두고 맨 뒤에 다시: %s", exc, path)
                        else:
                            logger.exception("체크포인트 처리 실패: %s", path)
                            note(exc, path)
                            failed.set()
                    elif isinstance(exc, sqlite3.DatabaseError) and not isinstance(exc, _SURE_ERRORS):
                        # 폴더가 아니라 우리 DB 의 일이다 (디스크가 참 · 깨짐 · 읽기 전용) - 더 걸어 봐야 넣지 못한다.
                        logger.exception("체크포인트 처리 실패: %s", path)
                        note(exc, path)
                        failed.set()
                        hopeless.set()
                    else:
                        what = troubled.failed(conn, checkpoint, exc)
                        logger.exception("폴더를 재다 오류 (%s): %s", what, path)
                        if what == troubled.AGAIN:
                            dispatcher.later(checkpoint["id"])
                        elif what != troubled.SPLIT:
                            dispatcher.set_aside(checkpoint["id"])
                            note(exc, path)
                        if what == troubled.HOPELESS:
                            failed.set()
                            hopeless.set()
                finally:
                    scan_now.BOARD.idle()
                    dispatcher.release(checkpoint["id"])
                if load is not None:
                    load.sample()

    def guarded_worker():
        # 연결 열기 · 체크포인트 집기처럼 위 try 밖에서 난 오류도 스레드만 조용히 끝내지 않게 -
        # 작업자가 다 그렇게 죽으면 대기가 남았는데 DRAIN_DONE 이 되어 세대가 '완료' 로 남고
        # 옛 세대가 지워졌다 (2026-12-13 검토). 한 줄일 때는 예전대로 부른 쪽으로 올라간다.
        try:
            worker()
        except Exception as exc:
            logger.exception("체크포인트 작업자가 멈췄습니다: %s", account.name)
            # 체크포인트 밖(연결 · 집기)에서 난 것도 밤 기록에 까닭을 - 없으면 화면이 '까닭 모름'
            # (2026-12-21 실기).
            detail_scan.clock_add(account.account_id, note=_note(scan_store.run_accounts.NOTE_ERROR, exc))
            failed.set()

    if workers <= 1:
        worker()
    else:
        threads = [
            threading.Thread(target=guarded_worker, name=f"smvwp-cp-{index}", daemon=True)
            for index in range(workers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    if failed.is_set() or troubled.waiting:
        return DRAIN_FAILED
    if interrupted.is_set():
        return DRAIN_INTERRUPTED
    if troubled.bad:
        with scan_store.patient_session(data_dir) as conn:
            if not troubled.close(conn, account.account_id, kind, generation):
                return DRAIN_FAILED
        logger.warning("%s: 폴더 %d개를 못 잼으로 두고 바퀴를 끝냅니다", account.name, len(troubled.bad))
    return DRAIN_DONE


# 잠겨 못 넣은 체크포인트를 맨 뒤로 미루는 번 (하나마다) - 넘으면 이 실행에서는 놓는다 (`_CheckpointDispatcher`).
BUSY_PUT_BACKS = 2
# 이만큼 놓았으면 잠김이 가시지 않는 것 - 그 계정의 작업자를 거둔다.
BUSY_GIVE_UPS = 3


# 두 몫을 차례로 돌 때 남기는 줄 - `diagnose` 가 진단 코드 O 칸으로 모은다 (`field_check._shift_order`).
SHIFT_LOG = "%s 몫 %d개 먼저, 그다음 %s %d개 (%s)"

DRAIN_DONE = "done"
DRAIN_INTERRUPTED = "interrupted"
DRAIN_FAILED = "error"


def _one_lane() -> bool:
    """이 실행이 한 갈래로만 도나 - 볼륨 프로세스 안(`scan_now.ROLE_GROUP`)이거나 동시 볼륨이 둘
    이상이면 아니다. 판이 없으면(시험이 바로 부른 것) 한 갈래로 본다."""

    if scan_now.BOARD.role == scan_now.ROLE_GROUP:
        return False
    return int(scan_now.BOARD.info("volumes", 1) or 1) <= 1


def _show_target(conn, run_id: str, account_id: str, kind: str, path: str) -> None:
    """'지금 이 경로' (표시 전용) - 못 적어도 스캔은 간다."""

    try:
        scan_store.set_current_target(conn, run_id, account_id, kind, path)
    except Exception as exc:
        sqlite_db.let_go(conn)
        logger.log(logging.INFO if sqlite_db.passes(exc) else logging.WARNING,
                   "지금 경로를 적지 못했습니다 (표시만 늦습니다, %s): %s", exc, path)


def _engine_plan(settings) -> "tuple[str, int, int]":
    """`(엔진, 동시 체크포인트 수, 순회 스레드 수)`.

    동시에 띄우는 요청의 총량은 엔진과 무관하게 `checkpoint_workers` 하나로
    정한다. 다만 **어디서 동시성을 내는지가 다르다.**

    - `du`: 체크포인트를 N개 동시에 처리하고, 각 `du` 는 한 줄로 걷는다.
    - 파이썬 순회: 체크포인트는 **하나씩** 처리하되 그 안에서 N개 스레드로
      걷는다.

    순회 쪽을 이렇게 나눈 이유는 큰 계정 때문이다. 체크포인트를 나눠 갖는
    방식은 서브트리가 여러 개일 때만 듣지만, 순회는 **서브트리 하나짜리
    계정에서도** 그 안을 동시에 판다 - 밤을 다 먹는 계정이 늘 그런 모양이다.

    덤으로 진행 표시가 되살아난다. 체크포인트를 하나씩 처리하면 "지금 이
    경로"가 뜻을 되찾기 때문이다 (`_drain_checkpoints` 의 `workers <= 1` 조건).
    """

    workers = max(1, settings.checkpoint_workers)
    if settings.scan_engine == config_module.SCAN_ENGINE_PYTHON:
        return detail_scan.ENGINE_PYTHON, 1, workers
    return detail_scan.ENGINE_DU, workers, 1


def _fair_order(data_dir: Path, accounts, settings=None, now: Optional[datetime] = None,
                later: Optional[Callable[[config_module.Account], bool]] = None) -> list:
    """이 밤에 돌 순서 (`scan_order` - 규칙은 그쪽에 있고 화면의 예고와 같이 쓴다).

    하다 만 계정, 한 번도 못 끝낸 계정, 상한(`detail_scan_max_age_days`)을 넘겨 못 본
    계정, **마지막 스캔 뒤로 많이 변한 계정**, 나머지는 오래전에 끝낸 것부터.

    예전에는 날짜로 시작 위치를 하루 한 칸씩 돌렸다. 하룻밤에 다 못 도는 밤이
    이어지면 그 한 칸으로는 따라잡지 못한다 - 계정 109개에 밤마다 50개면 어떤
    계정은 50일 연속 스캔되고 그다음 59일은 한 번도 안 된다. 하다 만 계정도 다음
    밤에 맨 뒤로 밀려 그 세대가 오래 끝나지 않았다. 그 뒤로는 오래된 순 하나였는데,
    그러면 어제 크게 늘어난 계정도 자기 차례까지 며칠을 기다린다.

    변한 계정을 앞세워도 상한이 그보다 먼저라 굶는 계정은 없다. 사용량을 모르면
    (표본이 없거나 이 규칙 전에 끝낸 스캔) 예전처럼 오래된 순이다. `now` 는 현지 시각.

    `later(계정)` 이 참인 계정은 이 시간대의 몫이 아니다 - 몫인 계정 뒤에 선다
    (`scan_order.deferred`, 상한을 넘긴 것은 예외)."""

    return [account for account, _later in _fair_ranked(data_dir, accounts, settings, now, later)]


def _fair_ranked(data_dir: Path, accounts, settings=None, now: Optional[datetime] = None,
                 later: Optional[Callable[[config_module.Account], bool]] = None) -> list:
    """`[(계정, 뒤 몫인가), ...]` - `_fair_order` 의 순서 그대로."""

    return [(account, deferred) for account, deferred, _reason in
            _fair_plan(data_dir, accounts, settings, now, later)]


def _fair_plan(data_dir: Path, accounts, settings=None, now: Optional[datetime] = None,
               later: Optional[Callable[[config_module.Account], bool]] = None,
               strict: bool = False, urgent: Optional[set] = None) -> list:
    """`[(계정, 뒤 몫인가, 까닭), ...]` - 까닭은 `scan_order.REASON_*` (요약 '지난밤' 이 남긴다).
    `strict` 는 `scan_order.deferred` 의 것 (`strict_shift`). `urgent` 를 주면 급한 계정을 담는다
    (`scan_order.urgent` - 빈 갈래가 먼저 집는다)."""

    settings = settings if settings is not None else config_module.Settings()
    now = now or datetime.now()
    latest = _latest_samples(data_dir, [account.account_id for account in accounts])
    candidates = []
    with scan_store.patient_session(data_dir) as conn:
        states = scan_store.account_states(conn)
        for index, account in enumerate(accounts):
            state = states.get(account.account_id) or scan_store.AccountScanState(
                account_id=account.account_id)
            sample = latest.get(account.account_id)
            drift = scan_order.drift_kb(sample, state.used_kb_at_scan)
            threshold = int(settings.growth_alert_min_kb)
            if drift is not None and drift >= threshold and state.last_completed_generation:
                # 계정 크기는 문턱을 넘길 만한 것만 묻는다 (바닥값보다 작게 변했으면
                # 계정이 얼마나 크든 '많이 변한' 것이 아니다).
                threshold = notable.growth_threshold_kb(
                    scan_store.measured_total_kb(
                        conn, account.account_id, state.last_completed_generation),
                    settings,
                )
            candidates.append(scan_order.Candidate(
                account_id=account.account_id,
                index=index,
                in_progress=scan_store.is_seeded(
                    conn, account.account_id, scan_store.BASELINE, state.working_generation),
                last_completed_at=(
                    scan_window.local_time_of(state.last_completed_at)
                    if state.last_completed_at else None
                ),
                drift_kb=drift,
                threshold_kb=threshold,
                tier=getattr(sample, "overall_tier", None) or tiers.UNKNOWN,
                later=bool(later(account)) if later is not None else False,
            ))
    ranked = scan_order.order(candidates, now, settings.detail_scan_max_age_days, strict)
    if urgent is not None:
        urgent.update(candidate.account_id for candidate, reason in ranked
                      if scan_order.urgent(reason, candidate.last_completed_at, now))
    return [(accounts[candidate.index], scan_order.deferred(candidate, reason, strict), reason)
            for candidate, reason in ranked]


def strict_shift(daytime: bool, settings) -> bool:
    """밤(주말 포함)은 프로젝트가 늘 먼저 - 상한을 넘긴 백업도 프로젝트 뒤 (2026-12-16 사용자 "밤엔
    프로젝트 계정 먼저"). 낮 스캔이 꺼져 있으면 백업이 돌 때가 밤뿐이라 예전처럼 상한을 넘긴 것은 앞에."""

    return not daytime and bool(getattr(settings, "daytime_scan", True))


def off_shift(daytime: bool) -> Callable[[config_module.Account], bool]:
    """이 시간대의 몫이 아닌 계정 - 낮이면 백업이 아닌 것, 밤(주말 포함)이면 백업.

    백업인지는 헬스체크와 같은 눈으로 본다 (`health.looks_like_backup` - 역할이 '백업'
    이거나, 역할이 미정이고 이름이 `*_backup` · `*_bak` 처럼 스스로 말한다)."""

    if daytime:
        return lambda account: not health.looks_like_backup(account)
    return health.looks_like_backup


def unfinished(accounts, outcomes) -> list:
    """몫을 다 돌고도 바퀴를 못 끝낸 계정들 (오류 · 안 보이는 경로 · 죽은 갈래) - 한 번 더 잰다 (낮이나 갈래가 하나인
    밤은 뒤 몫의 맨 앞에서, 여러 갈래인 밤은 프로젝트가 다 끝난 뒤 `_run_lanes` 의 `last_chance`).

    2026-12-29 사용자 "평일 밤도 장비를 놀게 할 필요 없으니, 프로젝트 계정 스캐닝이 끝났다면 백업 계정도 훑어야 함".
    판 .18.3 ~ .26.2 는 평일 밤에 백업을 아예 열지 않았고, 주말에도 못 끝낸 프로젝트가 하나 있으면 열지 않아 남은
    밤(주말이면 이틀)을 놀렸다. 못 끝낸 것은 이미 몫 안에서 다시 쟀으니, 백업과 함께 한 번 더 재는 것이 더 낫다."""

    done = {outcome.account_id for outcome in outcomes if outcome.baseline_status in (DRAIN_DONE, BASELINE_SKIPPED)}
    return [account for account in accounts if account.account_id not in done]


def working_hours(settings, clock: Callable[[], datetime]) -> Callable[[], bool]:
    """밤 · 주말 실행이 지금 사람이 일하는 시각(평소 시간창 밖 - 주말 낮)에 있나 - 부하 안전장치가 낮 기준
    (남 CPU 문턱)도 보게 (`loadguard.LoadGuard(day_hours=)`).

    2026-12-20 사용자 "금 22시 ~ 월 06시는 평일 밤처럼 걸되, 주말 출근한 인원들의 실제 작업 부하가 느껴지면
    다시 세기를 낮추는 (주말 낮) 보험"."""

    start = int(settings.detail_scan_window_start_hour)
    end = int(settings.detail_scan_window_end_hour)
    return lambda: not scan_window.is_within_window(clock(), start, end)


def scan_roots(account) -> Optional[List[str]]:
    """백업 계정이면 잴 위치들 - 계정 설정의 '담기는 위치' (`Account.backup_roots`), 아니면 None (계정 전체).

    백업 계정은 계정 전체를 재지 않는다 (2026-12-18 사용자 "계정 전체가 아니라 계정 설정에 담기는 위치를
    줄 거야"). 빈 목록이면 그 백업 계정은 재지 않는다 - 홈이 계정 설정에서 적으라고 알린다. 그 아래도 새로
    쓰인 것만 읽는다 (폴더 기억 `dir_memo` - 바뀌지 않은 폴더는 다시 읽지 않는다)."""

    if not health.looks_like_backup(account):
        return None
    return [str(root) for root in (getattr(account, "backup_roots", None) or []) if root]


def _journal_note(conn, run_id: str, account_ids, note: str) -> None:
    try:
        scan_store.run_accounts.set_note(conn, run_id, account_ids, note)
    except Exception:  # 기록 실패가 스캔을 막지 않는다
        sqlite_db.let_go(conn)      # 이 연결은 밤새 열려 있다 - 못 쓴 채 쥐고 있으면 아무도 DB 를 못 쓴다
        logger.warning("지난밤 기록(까닭)을 남기지 못했습니다", exc_info=True)


def _reconcile_journal(conn, run_id: str, outcomes) -> None:
    """갈래가 끝을 못 적은 계정 - 부모가 받은 결과로 적는다 (자식에서 DB 가 잠겨 못 쓴 것)."""

    run_accounts = scan_store.run_accounts
    try:
        statuses = run_accounts.statuses(conn, run_id)
        for outcome in outcomes:
            if statuses.get(outcome.account_id) == run_accounts.RUNNING:
                run_accounts.ended(conn, run_id, outcome.account_id, outcome.baseline_status,
                                   outcome.baseline_generation, None)
    except Exception:  # 기록 실패가 스캔을 막지 않는다
        sqlite_db.let_go(conn)
        logger.warning("지난밤 기록(끝 맞추기)을 남기지 못했습니다", exc_info=True)


def _close_journal(conn, run_id: str) -> None:
    """실행이 끝나는데 아직 '도는 중' 인 계정 줄 - 까닭이 없으면 '끝을 못 적음' 과 끝 시각을."""

    run_accounts = scan_store.run_accounts
    try:
        running = [account_id for account_id, status in run_accounts.statuses(conn, run_id).items()
                   if status == run_accounts.RUNNING]
        if running:
            run_accounts.set_note(conn, run_id, running, run_accounts.NOTE_NO_END,
                                  only_status=run_accounts.RUNNING, ended_at=scan_store.utc_now_iso())
    except Exception:  # 기록 실패가 스캔을 막지 않는다
        sqlite_db.let_go(conn)
        logger.warning("지난밤 기록(마무리)을 남기지 못했습니다", exc_info=True)


def shift_phases(accounts: list, deferred_ids) -> List[list]:
    """`[몫, 뒤 몫]` (빈 것은 뺀다) - 순서는 그대로 두고 둘로 가른다."""

    first = [account for account in accounts if account.account_id not in deferred_ids]
    second = [account for account in accounts if account.account_id in deferred_ids]
    return [phase for phase in (first, second) if phase]


def _latest_samples(data_dir: Path, account_ids) -> dict:
    """계정마다 가장 최근 표본. 못 읽으면 빈 것 - 순서가 예전(오래된 순)으로 돌아갈 뿐이다."""

    try:
        with store.session(data_dir) as conn:
            return store.latest_samples(conn, list(account_ids))
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("표본을 읽지 못해 스캔 순서를 오래된 순으로 정합니다")
        return {}


def record_scan_usage(data_dir: Path, account_id: str, conn=None) -> Optional[int]:
    """계정의 세대를 끝낸 지금, 표본이 말하는 사용량을 스캔 상태에 남긴다.

    다음 밤들이 "그 뒤로 얼마나 변했나" 를 이것과 견준다 (`scan_order`). 표본이
    없으면 비워 둔다 - 그 계정은 변한 계정으로 앞서지 않을 뿐 예전처럼 돈다."""

    used = scan_order.usage_kb(_latest_samples(data_dir, [account_id]).get(account_id))
    if conn is not None:
        scan_store.set_scan_usage(conn, account_id, used)
    else:
        with scan_store.session(data_dir) as own:
            scan_store.set_scan_usage(own, account_id, used)
    return used


def fill_recent(data_dir: Path, config: config_module.AppConfig) -> int:
    """'최근 늘어난 곳' 을 이 판 전 기록으로 - 계정마다 한 번 (`scan_store.changes.backfill`). 넣은 줄 수.

    야간 · 낮 스캔을 시작할 때와 `prepare` 가 부른다 (2026-12-16 사용자 "기존 데이터로 못 하나, 꼭
    하룻밤 지나야 되나")."""

    with scan_store.session(data_dir) as conn:
        added = scan_store.changes.backfill(conn, config_module.enabled_accounts(config))
    if added:
        logger.info("최근 늘어난 곳 - 지난 기록으로 %d줄 채움", added)
    return added


def fill_ledgers(data_dir: Path, config: config_module.AppConfig) -> int:
    """대장이 아직 없는 계정을 마지막으로 끝낸 바퀴로 시작한다 (업데이트 준비). 시작한 계정 수."""

    filled = 0
    with scan_store.session(data_dir) as conn:
        for account in config_module.enabled_accounts(config):
            if account.kind_is_backup or run_ledger.path_for(data_dir, account.account_id).exists():
                continue
            state = scan_store.get_account_state(conn, account.account_id)
            if not state.last_completed_generation:
                continue
            filled += bool(run_ledger.record(
                conn, data_dir, account.account_id, state.last_completed_generation, account.path,
                state.last_completed_at))
    return filled


def backfill_scan_usage(data_dir: Path, config: config_module.AppConfig) -> int:
    """이 규칙 전에 끝난 스캔에 그때의 사용량을 채운다. 채운 계정 수를 준다.

    끝낸 시각의(또는 그 직전의) 표본을 이력에서 찾는다 - 계정마다 인덱스로 한 줄.
    야간 스캔을 시작할 때와 `prepare` 가 부른다. 이미 있는 계정은 건드리지 않는다."""

    with scan_store.session(data_dir) as conn:
        states = scan_store.account_states(conn)
    missing = [
        (account.account_id, states[account.account_id].last_completed_at)
        for account in config.accounts
        if account.account_id in states
        and states[account.account_id].last_completed_at
        and states[account.account_id].used_kb_at_scan is None
    ]
    if not missing:
        return 0
    found = {}
    try:
        with store.session(data_dir) as conn:
            for account_id, finished_at in missing:
                used = scan_order.usage_kb(store.sample_at(conn, account_id, finished_at))
                if used is not None:
                    found[account_id] = used
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("스캔 때의 사용량을 채우지 못했습니다 (순서는 오래된 순으로 돕니다)")
        return 0
    if found:
        with scan_store.session(data_dir) as conn:
            for account_id, used in found.items():
                scan_store.set_scan_usage(conn, account_id, used)
    return len(found)


# 계정을 시작할 때 저장소의 첫 답을 기다리는 한도 (초). 그래도 답이 없으면 '볼 수 없음' 으로 두고 다음 계정으로 간다 -
# 예전에는 끊긴 볼륨의 계정 하나가 갈래 하나를 밤새 붙들었다 (2026-12-26). 그 계정은 나중에 다시 (`UNSEEN_WAITS`).
ACCOUNT_ANSWER_SECONDS = 60.0


def _default_top_level_lister(account_path: str) -> List[str]:
    return detail_scan.list_immediate_subdirs(account_path)


def _process_baseline(
    conn,
    data_dir: Path,
    account: config_module.Account,
    settings: config_module.Settings,
    clock: Callable[[], datetime],
    should_stop: Callable[[], bool],
    deadline_reached: Callable[[], bool],
    top_level_lister: Callable[[str], List[str]],
    load=None,
    run_id: Optional[str] = None,
) -> "tuple[str, int]":
    state = scan_store.get_account_state(conn, account.account_id)
    generation = state.working_generation

    # 체크포인트를 깔 때만이 아니라 **이어 잴 때도** 먼저 본다. 마운트가 빠진 밤에
    # 이어 재면 깔려 있던 체크포인트가 전부 '사라진 경로' 로 0 이 되어 결국 빈
    # 세대가 완료된다.
    roots = scan_roots(account)
    try:
        # 백업 계정은 계정 설정의 '담기는 위치' 아래만 (`scan_roots`). 없는 위치는 빼고 알린다.
        if roots:
            top_dirs = answers.within(ACCOUNT_ANSWER_SECONDS,
                                      lambda: [root for root in roots if os.path.isdir(root)], account.path)
        else:
            top_dirs = answers.listed(account.path, lambda: top_level_lister(account.path), ACCOUNT_ANSWER_SECONDS)
    except answers.NoAnswer as exc:
        logger.warning("%s: %s - 이번엔 건너뛰고 지난 결과를 그대로 둡니다", account.name, exc.strerror)
        scan_store.mark_unavailable(conn, account.account_id, UNAVAILABLE_UNREADABLE, exc.strerror[:300],
                                    _utc_iso(clock()))
        return BASELINE_UNAVAILABLE, generation
    if roots:
        if len(top_dirs) < len(roots):
            logger.warning("%s: 담기는 위치 가운데 없는 것이 있습니다 (%s) - 있는 것만 잽니다", account.name,
                           ", ".join(root for root in roots if root not in top_dirs))
        if not top_dirs:
            logger.warning("%s: 담기는 위치를 하나도 볼 수 없어 이번엔 건너뜁니다", account.name)
            scan_store.mark_unavailable(conn, account.account_id, UNAVAILABLE_UNREADABLE,
                                        ", ".join(roots)[:300], _utc_iso(clock()))
            return BASELINE_UNAVAILABLE, generation
        seeded = set(scan_store.seeded_roots(conn, account.account_id, scan_store.BASELINE, generation))
        # 계정 전체(또는 다른 위치)로 깔아 둔 세대이거나 위치가 새로 늘었다. 위치 하나가 잠깐 안 보이는
        # 것만으로는 처음부터 하지 않는다 - 다른 위치에서 쌓은 것을 버리지 않게.
        if seeded and (seeded - set(roots) or set(top_dirs) - seeded):
            # 섞지 않고 위치로 처음부터 (우리 DB 줄만 지운다)
            logger.info("%s: 잴 범위가 바뀌어 세대 %s 를 담기는 위치로 처음부터 잽니다", account.name, generation)
            scan_store.reset_generation(conn, account.account_id, scan_store.BASELINE, generation)
    unseen = _unavailable_reason(conn, account, state, top_dirs)
    if unseen is not None:
        reason, detail = unseen
        logger.warning(
            "%s: 계정 경로를 볼 수 없어(%s %s) 이 밤은 건너뛰고 지난 결과를 그대로 둡니다",
            account.name, reason, detail,
        )
        # 창은 이 로그를 못 본다 - 화면과 보고서가 알릴 수 있게 남긴다.
        scan_store.mark_unavailable(conn, account.account_id, reason, detail, _utc_iso(clock()))
        return BASELINE_UNAVAILABLE, generation
    if state.unavailable_at:
        scan_store.clear_unavailable(conn, account.account_id)

    if not scan_store.is_seeded(conn, account.account_id, scan_store.BASELINE, generation):
        _note_entrance(conn, account, generation, roots, top_dirs)
        scan_store.seed_checkpoints(conn, account.account_id, scan_store.BASELINE, generation, top_dirs)

    engine, checkpoint_workers, walk_workers = _engine_plan(settings)
    # 백업 쪽 계정이면 지난 대조가 남긴 프로젝트의 `run/BACKUP` 아래 이름 - 깊어도 남긴다.
    try:
        watch = health.watch_names(conn, account.account_id) or None
    except Exception:  # pragma: no cover - 방어적 처리 (이름 없이도 스캔은 돈다)
        logger.exception("%s: 백업 대조용 이름을 읽지 못했습니다 (깊이 제한대로 잽니다)", account.name)
        watch = None

    names = _name_collector(conn, data_dir, account, generation, engine)
    memo = _dir_memo(data_dir, account, settings, generation, engine)
    # 합계에 들지 않은 곳을 이름으로 남길 몫 (`left_out`) - 계정 하나가 DB 를 부풀리지 않게.
    budget = scan_store.left_rows.budget(conn, account.account_id, generation)
    # 검증별 - 이름 규칙 (`verify_files`, 설정 verify_rules). 이름 계산뿐이라 더 묻지 않는다.
    verify = verify_files.matcher_for(settings)
    # 걷는 중에도 묻는다 - 큰 폴더 하나(최대 15분)를 다 걷고서야 멈추지 않게 (게이트 없이)
    stop = raw_stop(should_stop)
    # 부하 안전장치가 세우면 걷던 자리에서 1초 안에 선다 (`loadwatch.VolumeGate.permit`)
    hold = getattr(should_stop, "hold", None)

    def handle(worker_conn, checkpoint):
        detail_scan.process_one_checkpoint(
            worker_conn,
            checkpoint,
            settings.detail_task_timeout_seconds,
            max_depth=settings.detail_scan_max_depth,
            generation=generation,
            engine=engine,
            workers=walk_workers,
            cold_days=settings.detail_scan_cold_days,
            deep_min_kb=settings.detail_scan_deep_min_kb or None,
            run_min_kb=settings.detail_scan_run_min_kb or None,
            watch_names=watch,
            names=names,
            stop=stop,
            verify=verify,
            memo=memo,
            hold=hold,
            budget=budget,
        )

    drained = _drain_checkpoints(
        data_dir,
        account,
        scan_store.BASELINE,
        generation,
        checkpoint_workers,
        handle,
        should_stop,
        deadline_reached,
        load,
        run_id,
    )
    if drained != DRAIN_DONE:
        return drained, generation
    # 다 비웠다는데 대기가 남았으면 세대를 끝내지 않는다 - 끝내면 그 아래는 이 바퀴에서 아무도
    # 재지 않고, 옛 세대까지 지운다 (`finish_generation`). 남은 것은 다음 실행이 잇는다.
    left = scan_store.next_pending(conn, account.account_id, scan_store.BASELINE, generation)
    if left is not None:
        logger.error("계정 %s: 다 비웠다는데 대기 체크포인트가 남았습니다 (%s) - 세대를 끝내지 않고 "
                     "다음 실행이 잇습니다", account.name, left["path"])
        detail_scan.clock_add(account.account_id, note=scan_store.run_accounts.note_text(
            scan_store.run_accounts.NOTE_CHECKPOINT, f"대기 남음 {left['path']}"))
        return DRAIN_FAILED, generation

    # 결과는 체크포인트를 처리하면서 이미 baseline_results에 들어갔다
    # (`du -k` 한 번이 서브트리 전체를 주므로). 예전처럼 끝에서 체크포인트를
    # 훑어 만들 필요가 없다 - 그렇게 하면 쪼개진 서브트리의 내부가 통째로
    # 빠진다.
    # 끝낸 시각은 이 스캔의 시계로 남긴다 - "이 밤에 이미 끝냈나" 를 그것으로 본다.
    finish_generation(conn, data_dir, account, generation, settings, clock())
    return "done", generation


def _note_entrance(conn, account, generation: int, roots, top_dirs) -> None:
    """바퀴를 깔 때 한 번 - 계정 바로 아래에서 재지 않는 것 (스냅샷 · 링크로 건 폴더 · 낱개 파일 · 담기는 위치 밖) 을 남긴다
    (`left_out.survey`). 덤이다 - 못 살펴도, 못 적어도 스캔은 그대로 돈다."""

    try:
        rows = answers.within(ACCOUNT_ANSWER_SECONDS, lambda: left_out.survey(account.path, roots or None), account.path)
    except Exception:
        logger.warning("%s: 계정 바로 아래에서 빠지는 것을 살피지 못했습니다 (재는 것은 그대로입니다)", account.name,
                       exc_info=True)
        rows = [left_out.Row(left_out.START, "", left_out.UNSEEN)]
    # 담기는 위치인데 지금 없는 것 - 아무도 재지 않는다
    rows += [left_out.Row(left_out.DIR, root, partial_read.GONE) for root in roots or () if root not in top_dirs]
    try:
        scan_store.left_rows.clear(conn, account.account_id, generation, commit=False)
        scan_store.left_rows.save(conn, account.account_id, generation, rows)
    except Exception:
        sqlite_db.let_go(conn)
        logger.warning("%s: 계정 바로 아래에서 빠지는 것을 남기지 못했습니다", account.name, exc_info=True)


def _dir_memo(data_dir: Path, account, settings, generation: int, engine: str):
    """백업 계정이면 폴더 기억 (`dir_memo.Store`), 아니면 None.

    프로젝트 계정은 낮에 사람들이 파일을 제자리에서 고쳐 쓴다 - 폴더 시각이 그대로라 놓친다.
    백업은 새로 쓰기만 한다 (사용자, 2026-12-13). 순회 엔진만 (`du` 는 폴더를 따로 보지 않는다)."""

    days = getattr(settings, "backup_reread_days", 0)
    if engine != detail_scan.ENGINE_PYTHON or days <= 0 or not health.looks_like_backup(account):
        return None
    return dir_memo.Store(data_dir, account.account_id, days, generation)


def _memo_line(data_dir: Path, account, generation: int) -> None:
    """바퀴를 끝낸 백업 계정 - 폴더를 몇 개 다시 읽고 몇 개는 기억을 썼나 (로그 한 줄)."""

    counts = dir_memo.pass_counts(data_dir, account.account_id, generation)
    if counts and sum(counts):
        read, reused = counts
        logger.info("폴더 기억 %s: 다시 읽음 %d · 그대로 %d (%.0f%%)", account.name, read, reused,
                    100.0 * reused / (read + reused))


def _name_collector(conn, data_dir: Path, account, generation: int, engine: str):
    """이름 목록을 켠 계정이면 이 바퀴의 조각 모음 (`search_index.Collector`), 아니면 None.

    순회 엔진만 이름을 본다 (`du` 는 합계만 준다). 바퀴 도중에 켰으면 그 바퀴의 목록은
    일부라고 표시한다."""

    if not account.search_indexing or engine != detail_scan.ENGINE_PYTHON:
        return None
    try:
        late = scan_store.has_progress(conn, account.account_id, scan_store.BASELINE, generation)
        return search_index.Collector(data_dir, account.account_id, generation, late=late)
    except OSError:
        logger.warning("%s: 이름 목록 자리를 만들지 못했습니다 (크기만 잽니다)", account.name,
                       exc_info=True)
        return None


def _merge_names(data_dir: Path, account, generation: int, finished_at: datetime) -> "tuple[str, int]":
    """바퀴를 끝낸 계정의 이름 조각을 하나로 (`search_index.merge`). `(상태, 줄 수)`.

    실패해도 이미 저장한 크기 결과는 그대로다 - 이름은 덤이다. 지난 목록도 그대로 남는다."""

    if not account.search_indexing:
        return "skipped", 0
    try:
        head = search_index.merge(
            data_dir, account.account_id, generation, account.path, _utc_iso(finished_at),
            exclude_names=detail_scan.SNAPSHOT_DIR_NAMES)
    except Exception:
        logger.exception("이름 목록을 잇지 못했습니다: %s", account.name)
        return "error", 0
    if head is None:
        return "skipped", 0
    # `smvwp_cli.py diagnose` 가 이 줄을 모은다.
    logger.info("이름 목록 %s: %d개, %.1fMB, %.1f초%s", account.name, head["lines"],
                head["bytes"] / 1024 / 1024, head["seconds"], " (일부)" if head["partial"] else "")
    return "done", head["lines"]


def finish_generation(conn, data_dir: Path, account, generation: int, settings,
                      now: datetime) -> None:
    """한 계정의 세대를 끝낸다 - 완료 표시, 그때의 사용량, 폴더 이력, 옛 세대 정리.

    `now` 는 스캔의 시계(현지 또는 시간대 있는 시각)."""

    finished = _utc_iso(now)
    sqlite_db.retry_busy(conn, lambda: scan_store.mark_generation_completed(
        conn, account.account_id, generation, completed_at=finished))
    # 이때의 사용량을 남긴다 - 다음 밤들이 "그 뒤로 얼마나 변했나" 를 보고 많이 변한
    # 계정을 먼저 돈다 (`scan_order`).
    # 완료를 적은 뒤로는 무엇이 실패해도 오류로 올리지 않는다 - 다 잰 계정이 '오류' 가 된다.
    try:
        record_scan_usage(data_dir, account.account_id, conn=conn)
    except Exception:
        sqlite_db.let_go(conn)
        logger.warning("끝낸 때의 사용량을 남기지 못했습니다: %s", account.name, exc_info=True)
    # 잰 범위 - 계정 전체면 빈 글, 백업 계정은 담기는 위치 (`scan_roots`). 앞 바퀴와 범위가 다르면 견주지
    # 않는다 - 계정 전체로 잰 앞 바퀴와 위치만 잰 이 바퀴를 견주면 위치 밖이 모두 '줄었다' 가 된다.
    roots = scan_roots(account)
    scope = json.dumps(sorted(roots)) if roots else ""
    scope_key = SCOPE_META + account.account_id
    try:
        same_scope = (scan_store.get_meta(conn, scope_key) or "") == scope
    except Exception:  # pragma: no cover - 방어적 처리
        same_scope = not scope
    # 계정 바로 아래 폴더의 크기를 오래 남긴다 - 결과는 두 바퀴만 남는다. 기록 실패가
    # 세대를 끝내지 못하게 하지는 않는다. 위치만 잰 백업 계정은 남기지 않는다 (계정 바로 아래가 아니다).
    try:
        if not roots:
            scan_store.record_folder_history(conn, account.account_id, generation, account.path, finished)
        scan_store.prune_folder_history(conn, settings.folder_history_days)
    except Exception:
        sqlite_db.let_go(conn)
        logger.exception("폴더 이력을 남기지 못했습니다: %s", account.name)
    # 바로 앞 바퀴와 견줘 크게 바뀐 폴더 · 큰 파일 (`scan_store.changes`, '최근 늘어난 곳') - 옛 세대를
    # 지우기 전에. 폴더 이력 다음이어야 앞 바퀴를 끝낸 때를 폴더 이력에서 찾는다.
    try:
        if same_scope:
            recorded = scan_store.changes.record(conn, account.account_id, generation, finished, account.path)
        else:
            recorded = 0
            logger.info("%s: 잰 범위가 앞 바퀴와 달라 바뀐 곳을 견주지 않습니다", account.name)
        scan_store.changes.prune(conn)
        if recorded:
            logger.info("바뀐 곳 %s: %d줄", account.name, recorded)
    except Exception:
        sqlite_db.let_go(conn)
        logger.exception("바뀐 곳을 남기지 못했습니다: %s", account.name)
    # run 대장 - 지워도 남는 run 마다의 한 줄 (`run_ledger`). 백업 계정은 사본이라 적지 않는다.
    if not roots:
        try:
            if not account.kind_is_backup:
                run_ledger.record(conn, data_dir, account.account_id, generation, account.path, finished)
        except Exception:
            sqlite_db.let_go(conn)
            logger.warning("run 대장을 적지 못했습니다: %s", account.name, exc_info=True)
    if not same_scope:
        try:
            scan_store.set_meta(conn, scope_key, scope)
        except Exception:  # pragma: no cover - 방어적 처리
            sqlite_db.let_go(conn)
            logger.exception("잰 범위를 남기지 못했습니다: %s", account.name)
    # 화면이 읽는 요약 - 실행이 끝날 때까지 기다리지 않는다. 못 남기면 그때 다시 한다 (`_save_summaries`).
    try:
        save_summary(conn, account, settings)
    except Exception:
        sqlite_db.let_go(conn)
        logger.warning("요약을 남기지 못했습니다 (실행이 끝날 때 다시 합니다): %s", account.name, exc_info=True)
    # 정리가 실패해도 밖으로 내지 않는다. 예전에는 이 줄만 바깥이라, 여기서 DB 가 잠기면 '이어서 잽니다'
    # (`_process_account`) 가 **다음 세대를 처음부터** 한 번 더 쟀다 - 막 끝낸 계정을 통째로 (2026-12-26). 못 지운 것은
    # 다음 바퀴가 지운다.
    try:
        scan_store.prune_old_generations(conn, account.account_id, settings.detail_scan_keep_generations)
    except Exception:
        sqlite_db.let_go(conn)
        logger.warning("옛 세대를 정리하지 못했습니다 (다음 바퀴가 다시 합니다): %s", account.name, exc_info=True)


def _unavailable_reason(conn, account, state, top_dirs) -> "Optional[tuple[str, str]]":
    """계정 경로를 이 밤에 볼 수 없으면 `(까닭, 세부)`. 볼 수 있으면 None.

    까닭은 문장이 아니라 코드다 (`UNAVAILABLE_*`) - 화면이 자기 언어로 말한다.

    여기서 빈 세대를 '완료' 로 남기면 다음 밤의 비교 기준이 빈 세대가 된다 - 경로가
    돌아오는 순간 모든 디렉터리가 '새로 생김' 이 되고, 큰 것마다 급증 알림이
    나간다. 마운트가 빠지거나, 경로가 지워지거나 이름이 바뀌거나, 권한이 바뀐
    밤이 그렇다."""

    if top_dirs:
        return None

    def open_it() -> None:
        with os.scandir(account.path):
            pass

    try:
        answers.within(ACCOUNT_ANSWER_SECONDS, open_it, account.path)
    except OSError as exc:
        return UNAVAILABLE_UNREADABLE, str(exc.strerror or exc)
    previous = state.last_completed_generation
    if previous and scan_store.measured_total_kb(conn, account.account_id, previous) is not None:
        # 지난 세대에는 디렉터리가 있었는데 지금은 하나도 없다. 마운트가 빠지면
        # 마운트 지점이 빈 디렉터리로 남아 꼭 이렇게 보인다.
        return UNAVAILABLE_EMPTY, ""
    return None


# 바퀴를 끝낸 범위 (`finish_generation`) - `scan_meta` 열쇠 앞머리 + 계정 id, 값은 담기는 위치 JSON (전체면 빈 글).
SCOPE_META = "scan_scope:"

# 계정 경로를 이 밤에 볼 수 없어 건너뛰었다 (`_unavailable_reason`).
BASELINE_UNAVAILABLE = "unavailable"
# 그 까닭: 경로를 열 수 없다 (없음·권한·마운트 오류) / 지난번엔 디렉터리가 있었는데 비어 보인다.
UNAVAILABLE_UNREADABLE = "unreadable"
UNAVAILABLE_EMPTY = "empty"


def _process_account(
    conn,
    data_dir: Path,
    account: config_module.Account,
    settings: config_module.Settings,
    clock: Callable[[], datetime],
    should_stop: Callable[[], bool],
    deadline_reached: Callable[[], bool],
    top_level_lister: Callable[[str], List[str]],
    load=None,
    run_id: Optional[str] = None,
    lane: Optional[int] = None,
) -> AccountOutcome:
    started = time.monotonic()
    logger.info("계정 시작 %s (%s)", account.name, account.path)
    since = _journal_start(conn, run_id, account, lane, getattr(should_stop, "paused", None))
    waits = list(ACCOUNT_RETRY_WAITS)
    try:
        while True:
            try:
                baseline_status, generation = _process_baseline(
                    conn, data_dir, account, settings, clock, should_stop, deadline_reached,
                    top_level_lister, load, run_id
                )
                break
            except Exception as exc:
                # 스캔 DB 잠김 · NFS 의 잠깐은 지나간다 - 끝낸 폴더는 남아 있으니 쉬었다 그 자리부터 잇는다.
                sqlite_db.let_go(conn)      # 쉬는 동안 · 까닭을 적는 동안 우리가 쥐고 있지 않게
                if not waits or not sqlite_db.passes(exc) or deadline_reached():
                    raise
                wait = waits.pop(0)
                locked = sqlite_db.is_busy(exc)
                logger.warning("%s: %s %.0f초 뒤 이어서 잽니다 (%s)", account.name,
                               "스캔 DB 가 잠겨" if locked else "스캔 DB 를 잠깐 못 읽어", wait,
                               feedback.exception_code(exc))
                if locked:
                    lock_log.write(data_dir, lock_log.AGAIN, account=account.name, seconds=wait, round=0)
                _sleep(wait)
    except BaseException as exc:
        _journal_end(conn, run_id, account, scan_store.run_accounts.FAILED, None, since,
                     note=_note(scan_store.run_accounts.NOTE_ERROR, exc))
        raise
    note = _journal_end(conn, run_id, account, baseline_status, generation, since)
    logger.info("계정 끝 %s: %s, 세대 %s, %.1f분", account.name, baseline_status, generation,
                (time.monotonic() - started) / 60)
    # 이름 목록은 바퀴를 끝낸 계정만 잇는다. 경로를 못 보는 밤에 이으면 '아무것도 없다' 로
    # 그 계정의 목록을 통째로 바꾼다.
    if baseline_status != DRAIN_DONE:
        return AccountOutcome(
            account_id=account.account_id,
            account_name=account.name,
            baseline_status=baseline_status,
            baseline_generation=generation,
            busy=baseline_status == DRAIN_FAILED and "database is locked" in (note or ""),
        )

    index_started = time.monotonic()
    search_status, search_entries = _merge_names(data_dir, account, generation, clock())
    if search_status != "skipped":
        _journal_index(conn, run_id, account, time.monotonic() - index_started)
    _memo_line(data_dir, account, generation)
    return AccountOutcome(
        account_id=account.account_id,
        account_name=account.name,
        baseline_status=baseline_status,
        baseline_generation=generation,
        search_status=search_status,
        search_entries=search_entries,
    )


# 계정을 재다 스캔 DB 가 잠겨 멈췄을 때 쉬었다 이어 재는 초들 (`_process_account`).
ACCOUNT_RETRY_WAITS = (30.0, 120.0)
_sleep = time.sleep


def _note(code: str, exc: BaseException, where: str = "") -> str:
    """밤 기록의 까닭 - `코드|E-…-OE [판 파일:줄 함수 < 부른 자리] 경로 종류: 글`.

    파일 · 줄을 글로도 남긴다 - 코드는 그 판의 소스로만 풀려, 판을 올린 뒤에는 엉뚱한 줄이 된다
    (`error_report` 가 읽는다).

    길이(`NOTE_CHARS`)를 넘으면 **경로의 앞**을 줄인다. 예전에는 끝의 오류 글이 잘려, 경로가 긴 계정은 스캔 DB 가
    잠겨 못 끝낸 것인지 알 수 없었다 - 그 밤에 다시 재는 줄(`AccountOutcome.busy`)에서 빠지고 오류 보고는
    '예상하지 못한 오류' 였다 (2026-12-25)."""

    head = (feedback.exception_code(exc), feedback.exception_place(exc))
    error = f"{type(exc).__name__}: {exc}"

    def detail(path: str) -> str:
        return " ".join(part for part in (*head, path, error) if part)

    over = len(f"{code}|{detail(where)}") - scan_store.run_accounts.NOTE_CHARS
    if where and over > 0:
        where = "…" + where[over + 1:]
    return scan_store.run_accounts.note_text(code, detail(where))


# 밤 기록(끝)을 쓰다 스캔 DB 가 잠겼으면 이만큼 쉬고 다시 - 못 쓰면 화면에 '끝 기록 없음' 으로 남는다.
JOURNAL_RETRY_WAITS = (2.0, 5.0, 15.0)


def _journal_write(conn, account, what: str, write) -> None:
    waits = list(JOURNAL_RETRY_WAITS)
    while True:
        try:
            write()
            return
        except Exception as exc:  # 기록 실패가 스캔을 막지 않는다
            sqlite_db.let_go(conn)      # 쉬는 동안에도 쥐고 있지 않는다
            if waits and sqlite_db.passes(exc):
                _sleep(waits.pop(0))
                continue
            logger.warning("%s: 지난밤 기록(%s)을 남기지 못했습니다", account.name, what, exc_info=True)
            return


def _journal_start(conn, run_id: Optional[str], account, lane: Optional[int] = None,
                   paused: Optional[Callable[[], float]] = None) -> Optional[str]:
    """요약 '지난밤' 의 줄 - 계정을 시작했다, 어느 갈래에서 (`scan_store.run_accounts`). 못 써도 스캔은 돈다.
    시간을 어디에 쓰나도 여기서부터 잰다 (`detail_scan.begin_clock` - `paused` 는 그 갈래가 안전장치로 선 시간)."""

    detail_scan.begin_clock(account.account_id, paused)
    if not run_id:
        return None
    try:
        return scan_store.run_accounts.started(conn, run_id, account.account_id, lane=lane)
    except Exception:  # 기록 실패가 스캔을 막지 않는다
        sqlite_db.let_go(conn)
        logger.warning("%s: 지난밤 기록(시작)을 남기지 못했습니다", account.name, exc_info=True)
        return None


def _journal_end(conn, run_id: Optional[str], account, status: str, generation, since: Optional[str],
                 note: Optional[str] = None) -> Optional[str]:
    """끝난 까닭을 돌려준다 (없으면 None)."""

    clock = detail_scan.take_clock(account.account_id)
    note = note or (clock.note if clock is not None and clock.note else None)
    if not run_id:
        return note
    _journal_write(conn, account, "끝", lambda: scan_store.run_accounts.ended(
        conn, run_id, account.account_id, status, generation, since, note=note, clock=clock))
    return note


def _journal_index(conn, run_id: Optional[str], account, seconds: float) -> None:
    if run_id:
        _journal_write(conn, account, "이름 목록", lambda: scan_store.run_accounts.index_done(
            conn, run_id, account.account_id, seconds))


def _failed(outcome: "AccountOutcome") -> bool:
    """오류로 못 끝냈나 (스캔 DB 잠김은 따로 - `busy`)."""

    return outcome.baseline_status == DRAIN_FAILED and not outcome.busy


def _unseen(outcome: "AccountOutcome") -> bool:
    """계정 경로를 볼 수 없었나 (답 없는 저장소 · 빠진 마운트 · 없는 경로)."""

    return outcome.baseline_status == BASELINE_UNAVAILABLE


def _process_account_safely(conn, data_dir, account, *args) -> "AccountOutcome":
    """`_process_account` - 그 계정에서 예외가 나도 갈래의 다음 계정은 돈다.

    예전에는 예외가 갈래 밖으로 나가 그 갈래에 줄 선 계정이 모두 그 밤 '차례 전에 끝남'
    이 됐다 (2026-12-18 사용자 "상세 스캔 결과에 오류도 있었음 · 차례 전에 끝난 이유는"). 까닭은
    밤 기록에 이미 남았다 (`_process_account`)."""

    try:
        return _process_account(conn, data_dir, account, *args)
    except Exception as exc:
        logger.exception("계정 %s 를 재다 오류 - 갈래는 다음 계정으로 갑니다", account.name)
        sqlite_db.let_go(conn)
        return AccountOutcome(account_id=account.account_id, account_name=account.name,
                              baseline_status=DRAIN_FAILED, baseline_generation=None,
                              busy=sqlite_db.is_busy(exc))


# 잠겨서 못 끝낸 계정을 이 실행 안에서 다시 하기 전에 쉬는 초들 (갈래가 여럿이면 그동안 다른 계정을 돈다).
LOCK_ROUND_WAITS = (60.0, 300.0)


def _again_after_lock(data_dir: Path, accounts, outcomes: List["AccountOutcome"], run_one, stopped) -> None:
    """하나씩 돌 때 - 스캔 DB 가 잠겨 못 끝낸 계정을 **이 실행 안에서** 다시 잰다 (`outcomes` 를 새 결과로
    바꾼다). 갈래가 여럿이면 `_run_lanes` 가 같은 일을 한다.

    예전에는 다음 계정으로 넘어가기만 해서 그 계정은 다음 밤까지 빠졌다 (2026-12-23 사용자 "멈추고 냅두면
    그대로 전체 누락"). 끝낸 폴더는 남아 있어 그 자리부터 잇는다. 끝내 안 되면 `left` 로 남긴다."""

    by_id = {account.account_id: account for account in accounts}

    def failed() -> List[int]:
        return [index for index, outcome in enumerate(outcomes)
                if outcome.busy and outcome.account_id in by_id]

    for number, wait in enumerate(LOCK_ROUND_WAITS, 1):
        if not failed() or stopped():
            break
        logger.warning("스캔 DB 가 잠겨 못 끝낸 %d계정을 %.0f초 뒤 다시 잽니다 (%d/%d): %s", len(failed()), wait,
                       number, len(LOCK_ROUND_WAITS),
                       ", ".join(outcomes[index].account_name for index in failed()))
        until = time.monotonic() + wait
        while time.monotonic() < until and not stopped():
            _sleep(min(5.0, max(0.0, until - time.monotonic())))
        for index in failed():
            if stopped():
                break
            account = by_id[outcomes[index].account_id]
            lock_log.write(data_dir, lock_log.AGAIN, account=account.name, seconds=wait, round=number)
            outcomes[index] = run_one(account)
            if outcomes[index].baseline_status == DRAIN_DONE:
                lock_log.write(data_dir, lock_log.RECOVERED, account=account.name, account_id=account.account_id)
    for index in failed():
        lock_log.write(data_dir, lock_log.LEFT, account=outcomes[index].account_name,
                       account_id=outcomes[index].account_id)


def _again_after_error(accounts, outcomes: List["AccountOutcome"], run_one, stopped) -> None:
    """하나씩 돌 때 - 오류로 못 끝냈거나 경로가 안 보였던 계정을 다른 계정을 다 돈 뒤 한 번 더 (`_run_lanes` 와 같은
    약속). 끝낸 폴더는 남아 있어 다시 재는 값은 못 잰 폴더뿐이고, 재다 오류가 난 폴더는 맨 뒤로 간다 (`_Troubled`)."""

    by_id = {account.account_id: account for account in accounts}
    for index, outcome in enumerate(outcomes):
        if stopped():
            return
        if (_failed(outcome) or _unseen(outcome)) and outcome.account_id in by_id:
            logger.warning("%s %s 를 한 번 더 잽니다", "오류로 못 끝낸" if _failed(outcome) else "경로가 안 보였던",
                           outcome.account_name)
            outcomes[index] = run_one(by_id[outcome.account_id])


def _plan_rows(ranked, phases, lane_counts, skipped) -> list:
    """이 실행이 돌 차례 - 몫 · 까닭 (`scan_store.run_accounts.PlanRow`). 갈래는 빈 갈래가 집을 때 적는다."""

    run_accounts = scan_store.run_accounts
    reasons = {account.account_id: (deferred, reason) for account, deferred, reason in ranked}
    rows = []

    def row(account, phase: int, lane: int, status: str):
        deferred, reason = reasons.get(account.account_id, (False, scan_order.REASON_AGE))
        try:
            volume = paths.volume_key(Path(account.path))
        except Exception:  # pragma: no cover - 방어적 처리 (/proc/mounts 를 못 읽음)
            volume = ""
        rows.append(run_accounts.PlanRow(
            account_id=account.account_id, account_name=account.name, position=len(rows), phase=phase,
            lane=lane, volume=volume,
            share=run_accounts.SHARE_BACKUP if health.looks_like_backup(account) else run_accounts.SHARE_PROJECT,
            reason=reason, deferred=bool(deferred), status=status))

    for phase, (accounts, lanes) in enumerate(zip(phases, lane_counts)):
        for account in accounts:
            row(account, phase, run_accounts.LANE_OPEN if lanes > 1 else 0, run_accounts.PLANNED)
    by_id = {account.account_id: account for account, _deferred, _reason in ranked}
    for outcome in skipped:
        account = by_id.get(outcome.account_id)
        if account is not None:
            row(account, 0, 0, run_accounts.SKIPPED)
    return rows


def resolve_parallel_accounts(
    local_now: datetime, settings: config_module.Settings
) -> "tuple[int, bool]":
    """이 밤에 쓸 동시 실행 계정 수와, 그것이 주말 값인지를 돌려준다.

    주말에는 아침에 출근하는 인원이 평일의 10~20% 수준이라 더 세게 돌 수
    있다. "주말"의 정의는 `scan_window.weekend_at`에 있다 - 쉬는 날(토 · 일 · 공휴일)
    하루 종일과 그 전날 22시부터. 월요일 0~6시는 평일 밤이다 (2026-12-16 사용자 "주말은
    밤낮없이 주말로" - 예전에는 '끝나는 아침' 만 봐서 일요일 밤 · 토 · 일 낮이 평일이었다).

    **시간창 밖(=낮)에서 도는 실행에는 주말 규칙을 적용하지 않는다.** 낮에
    손으로 돌리는 것은 진단/복구 경로인데(DESIGN.md 1부 3절), 토요일 오후라도
    그때 자리에 있는 사람은 지금 일하고 있는 사람이다. 세게 돌려야 할 이유가
    있으면 `--parallel`로 의도를 밝히면 된다.
    """

    # 시간창 - 주말 이어 돌기 덩어리 안(토 · 일 낮)도 창 안이다. 예전에는 22~06시만 봐서 토 · 일 낮에 이어 도는
    # 스캔이 평일 밤 값 · '평일 밤' 표기였다 (2026-12-16 사용자 "주말은 밤낮없이 주말로 표기").
    within_window = scan_window.is_within_window(
        local_now,
        settings.detail_scan_window_start_hour,
        settings.detail_scan_window_end_hour,
        scan_window.weekend_through(settings),
    )
    if within_window and scan_window.weekend_at(
        local_now, settings.detail_scan_window_start_hour, scan_window.calendar_days_off(settings),
    ):
        return settings.weekend_parallel_accounts, True
    return settings.nightly_parallel_accounts, False


def _outcome_interrupted(outcome: AccountOutcome) -> bool:
    return outcome.baseline_status == "interrupted"


def _run_accounts_serial(
    data_dir: Path,
    accounts: List[config_module.Account],
    settings: config_module.Settings,
    clock,
    should_stop,
    deadline_reached,
    top_level_lister,
    load,
    run_id: str,
    outcomes: List[AccountOutcome],
    active: _ActiveCounter,
) -> str:
    """계정을 하나씩 순서대로. 연결은 계정마다 새로 연다 - NFS 핸들이 끊긴 연결은 다시는 안 되는데, 하나를 밤새 쓰면
    그 뒤 계정이 모두 그 연결로 못 끝낸다 (갈래로 돌 때는 원래 계정마다 하나다)."""

    def run_one(account):
        active.enter()
        try:
            with scan_store.patient_session(data_dir) as conn:
                return _process_account_safely(
                    conn, data_dir, account, settings, clock, should_stop, deadline_reached,
                    top_level_lister, load, run_id)
        except sqlite3.Error as exc:      # 연결을 못 열었다
            logger.exception("계정 %s 를 재려는데 스캔 DB 를 열지 못했습니다", account.name)
            return AccountOutcome(account_id=account.account_id, account_name=account.name,
                                  baseline_status=DRAIN_FAILED, baseline_generation=None,
                                  busy=sqlite_db.is_busy(exc))
        finally:
            active.leave()

    for account in accounts:
        if should_stop():
            return STATUS_STOPPED
        if deadline_reached():
            return STATUS_PAUSED
        outcome = run_one(account)
        outcomes.append(outcome)
        if _outcome_interrupted(outcome):
            return STATUS_STOPPED if should_stop() else STATUS_PAUSED
    _again_after_lock(data_dir, accounts, outcomes, run_one, lambda: should_stop() or deadline_reached())
    _again_after_error(accounts, outcomes, run_one, lambda: should_stop() or deadline_reached())
    if any(_outcome_interrupted(outcome) for outcome in outcomes):
        return STATUS_STOPPED if should_stop() else STATUS_PAUSED
    return STATUS_COMPLETED


def group_accounts_by_volume(
    accounts: List[config_module.Account],
) -> List[List[config_module.Account]]:
    """같은 저장소(볼륨)에 있는 계정들을 한 묶음으로 만든다.

    ## 왜 볼륨을 보나 - 실측이 정했다

    같은 디렉터리를 여러 갈래로 쪼개도 빨라지지 않았다:

        동시 4 -> 36.0초 / 동시 8 -> 35.7초 / 동시 16 -> 37.1초

    그런데 **서로 다른** 디렉터리 둘을 동시에 돌리면 각각 36초로 처리량이 배가 됐다. NetApp 은
    볼륨 단위로 처리 능력이 갈린다. 그래서 갈래는 다른 볼륨부터 찬다 (`lane_queue`). 한 볼륨에
    갈래를 더 걸어도 조금은 빨라진다 (T1214.1, 볼륨 일곱: 14갈래 161 · 21갈래 187 · 28갈래 223천/초).

    묶음 안의 순서는 유지한다 (`_fair_order`).
    """

    grouped = paths.group_by_volume(
        [(account.account_id, account.path) for account in accounts]
    )
    by_id = {account.account_id: account for account in accounts}
    return [
        [by_id[account_id] for account_id in ids]
        for ids in grouped.values()
        if ids
    ]


def volumes_of(accounts) -> Dict[str, str]:
    """`{계정: 볼륨}` - 빈 갈래가 다음 계정을 집을 때 (`lane_queue.LaneQueue`)."""

    grouped = paths.group_by_volume([(account.account_id, account.path) for account in accounts])
    return {account_id: volume for volume, ids in grouped.items() for account_id in ids}


# -- 갈래 ---------------------------------------------------------------------
#
# 갈래 하나는 계정 하나를 돈다. 끝나면 줄(`lane_queue.LaneQueue`)에서 다음 계정을 집는다 - 미리 나눠 두지
# 않으므로 큰 계정 하나가 뒤 계정들을 아침까지 막지 않는다 (2026-12-24 사용자 "차례 전에 끝났다고 하는데 ·
# 평일 밤 7x16 인데 너무 안 돌아").
#
# 갈래는 보통 프로세스다 (`scan_in_processes`). 스레드로 돌리면 갈래가 몇이든 **한 프로세스, 코어 하나**다 -
# 파이썬 순회는 stat 을 기다리는 동안 GIL 을 놓지만 그 사이의 일(경로·합계·힙)은 GIL 을 쥔다. 실측: 한
# 프로세스 8스레드는 4스레드와 같았고 두 프로세스로 4스레드씩이면 처리량이 2배였다 (`walker.ParallelWalker`).
#
# `spawn` 으로 띄운다. `fork` 는 잠금 갱신·상태 파일·부하 기록 스레드가 도는 중에
# 프로세스를 복사해, 그 스레드들이 쥔 잠금이 자식에서 영영 안 풀릴 수 있다.

# 자식이 잠금 파일을 다시 보는 간격 - 잃었으면 (다른 장비가 가져갔으면) 멈춘다.
CHILD_LOCK_CHECK_SECONDS = 60.0
# 빈 갈래가 있는데 걸 계정이 없을 때 (안전장치가 갈래를 줄임 · 남은 계정의 볼륨이 참) 다시 보는 간격.
LANE_POLL_SECONDS = 2.0
# 갈래가 죽은 계정을 다시 재기 전에 쉬는 초들 - 처음은 곧바로 맨 뒤에 세운다. 메모리가 모자라 프로세스가 안 뜨는 것도, 앱
# 폴더를 갈아 끼우는 동안 자식이 못 뜨는 것도 잠깐이면 지나간다. 끝낸 폴더는 남아 있어 다시 재는 값은 못 잰 폴더뿐이다.
DEATH_WAITS = (0.0, 600.0, 1800.0)
# 경로가 안 보였던 계정(답 없는 저장소 · 빠진 마운트)을 이 실행 안에서 다시 보기까지 쉬는 초들 - 파일서버도 automount
# 도 밤사이 돌아온다. 예전에는 22시에 안 보이면 그 밤을 통째로 잃었다. 사람이 누른 실행은 처음 하나만 쓴다 (앞에서
# 기다리는 사람이 있다).
UNSEEN_WAITS = (0.0, 900.0, 2700.0)
# 시간창이 끝난 뒤 · 멈추라 한 뒤 갈래가 돌아오기를 기다리는 한도 (초). 폴더 하나의 예산(15분)과 넣기 · 이름 목록 잇기를
# 넉넉히 덮는다. 넘으면 저장소가 답이 없는 것이다 - 그 갈래를 놓고 실행을 끝낸다. 예전에는 끝없이 기다렸고, 그동안 잠금을
# 쥐고 있어 다음 밤도 그다음 밤도 시작하지 못했다 (2026-12-26 점검).
LANE_GRACE_SECONDS = 40 * 60.0
STOP_GRACE_SECONDS = 10 * 60.0
# 쉬었다 다시 잴 까닭 (`_run_lanes`) - 스캔 DB 잠김 · 갈래가 죽음 · 경로가 안 보임.
AGAIN_LOCK = "lock"
AGAIN_DEATH = "death"
AGAIN_UNSEEN = "unseen"
# 계정을 끝낸 자식 프로세스가 나가기를 기다리는 한도 (초).
RETIRE_SECONDS = 10.0


def raw_stop(should_stop):
    """'멈출까?' 에서 차례 기다림(게이트)을 뺀 것 - 걷는 중에 물어도 막히지 않는다.

    순회 스레드가 게이트를 부르면 과부하로 차례를 기다리는 동안 걷던 폴더가 멈춰 선다."""

    return getattr(should_stop, "raw_stop", should_stop)


def _gated(gate, should_stop):
    """폴더로 가기 전 '멈출까?' 를 묻기 전에 차례부터 (`loadwatch.VolumeGate`). 없으면 그대로.

    걷는 중에 물을 '지금 몇 스레드?' (`hold` - 차례를 잃었으면 0) 도 달아 준다 (`_process_baseline`). `paused` 는
    지금까지 선 시간 (밤 기록에 남긴다 - `_journal_start`)."""

    if gate is None:
        return should_stop

    def ask() -> bool:
        gate.wait()
        return should_stop()

    ask.raw_stop = raw_stop(should_stop)
    ask.hold = gate.permit
    ask.paused = gate.paused
    return ask


class _Count:
    """스레드끼리 나누는 수 - `multiprocessing.Value` 와 같은 꼴 (`.value`)."""

    def __init__(self, value: int):
        self.value = value


class _Throttle:
    """세기를 갈래들에게 - 허용 갈래 수 · 갈래마다 순회 스레드 수 · 갈래마다 맡은 계정의 차례 (`loadwatch.VolumeGate`).

    부하 안전장치(`loadguard`)가 고친다 (`set_level` - 갈래 0 이면 모두 선다). 갈래가 프로세스로 돌면
    `multiprocessing` 공유 값이고, 자식에게는 풀을 만들 때 (`initializer`) 넘긴다 - spawn 은 공유 값을 그때만
    넘길 수 있다. 수 하나씩만 쓰고 읽어 잠금이 없다."""

    def __init__(self, top: int, processes: bool = False, threads: int = loadwatch.ALL_THREADS):
        top = max(1, int(top))
        if processes:
            import multiprocessing

            context = multiprocessing.get_context("spawn")
            self.allowed = context.Value("i", top, lock=False)
            self.threads = context.Value("i", int(threads), lock=False)
            self.turns = context.Array("i", top, lock=False)
        else:
            self.allowed = _Count(top)
            self.threads = _Count(int(threads))
            self.turns = [0] * top

    def set_allowed(self, level: int) -> None:
        self.allowed.value = int(level)

    def set_level(self, lanes: int, threads: int) -> None:
        self.threads.value = max(1, int(threads))
        self.allowed.value = int(lanes)

    def gate(self, name: str, should_stop, deadline_reached, lane: int = 0,
             turn: int = 1) -> "loadwatch.VolumeGate":
        return loadwatch.VolumeGate(name, self.allowed, self.turns, lane, turn,
                                    should_stop, deadline_reached, threads=self.threads)

    def clear(self, lane: int) -> None:
        """갈래가 죽었다 - 쥐고 있던 자리를 비운다 (안 비우면 뒤 갈래가 그 자리를 영영 기다린다)."""

        self.turns[lane] = 0

    def busy(self) -> int:
        """지금 계정을 맡은 갈래 수."""

        return sum(1 for turn in self.turns if turn > 0)

    def shared(self) -> tuple:
        return (self.allowed, self.turns, self.threads)


def _run_lanes(
    data_dir: Path,
    accounts: List[config_module.Account],
    lanes: int,
    per_volume: int,
    launch: Callable[[int, int, object], "concurrent.futures.Future"],
    should_stop: Callable[[], bool],
    past_deadline: Callable[[], bool],
    outcomes: List[AccountOutcome],
    throttle: Optional[_Throttle] = None,
    settled: Optional[Callable[[int, object, Optional[BaseException]], None]] = None,
    urgent: Collection[str] = (),
    abandon: Optional[Callable[[int, object], None]] = None,
    unseen_waits: Optional[Sequence[float]] = None,
    hand_over: bool = False,
    after: Collection[str] = (),
) -> str:
    """갈래들이 줄에서 계정을 집어 다 돌 때까지. 갈래를 띄우는 법(`launch(갈래, 차례, 계정)`)과 거두는 법
    (`settled(갈래, 계정, 예외 또는 None)`, 답이 없어 놓을 때는 `abandon(갈래, 계정)`)만 스레드와 프로세스가 다르다.

    - 안전장치가 갈래를 줄여 놓은 동안에는 새 계정을 시작하지 않는다 - 시작만 하고 선 계정이 늘지 않게.
    - 스캔 DB 가 잠겨 못 끝낸 계정은 `LOCK_ROUND_WAITS` 쉬고 이 실행 안에서 다시 (`_again_after_lock` 과 같은
      약속). 그동안 갈래는 다른 계정을 돈다.
    - 갈래가 죽으면(메모리 · 세그폴트 · kill) 그 계정을 맨 뒤에 다시 세운다. 또 죽으면 쉬었다 다시 (`DEATH_WAITS`).
    - 오류로 끝난 계정, 멈추라 하지 않았는데 돌아온 계정은 다른 계정을 다 건 뒤 한 번 더.
    - 경로가 안 보였던 계정은 `unseen_waits` 만큼 쉬며 다시 본다 (안 주면 다른 계정을 다 건 뒤 한 번).
    - 멈춤 요청 · 시간창이 끝나면 새로 걸지 않고, 도는 갈래가 폴더 사이에서 스스로 물러나기를 기다린다 - 길어야
      `LANE_GRACE_SECONDS` · `STOP_GRACE_SECONDS`. 그래도 안 돌아오면 놓는다.
    - `hand_over` (뒤 몫이 기다린다) 면 쉬었다 다시 잴 것만 남았을 때 기다리지 않고 끝낸다 - 못 끝낸 계정은 뒤 몫의
      맨 앞에서 다시 잰다 (`unfinished`). 안 보이는 경로 하나를 기다리느라 갈래를 한 시간 놀리지 않는다.
    - `after` 는 뒤 몫의 계정들 (밤의 백업) - 지금 걸 앞 몫이 없을 때만 빈 갈래가 집는다. 곧 다시 잴 앞 몫(잠김 ·
      죽은 갈래)이 있으면 갈래 하나는 남겨 둔다 - 백업 하나는 아침까지 돌 수 있어, 그 갈래를 넘기면 그 밤에는 못
      잰다. 끝내 못 끝낸 앞 몫은 앞 몫이 다 끝난 뒤 처음처럼 한 번 더 (`last_chance`).
    - 아무 갈래도 못 떴으면 예외다 - '다 돌았다' 가 아니다 (뒤 몫이 있으면 거기서 다시 띄워 본다)."""

    after = set(after)
    queue = lane_queue.LaneQueue(accounts, volumes_of(accounts), per_volume, urgent, after)
    idle = list(range(max(1, int(lanes))))
    pending: Dict[concurrent.futures.Future, tuple] = {}
    later: List[tuple] = []                      # (다시 잴 때, 계정, 까닭 `AGAIN_*`) - 쉬었다 다시 잴 것
    last_chance: List[object] = []               # 끝내 못 끝낸 앞 몫 - 앞 몫이 다 끝나면 한 번 더
    had_chance: Set[str] = set()
    kept: Dict[str, AccountOutcome] = {}         # 다시 재기로 한 계정의 앞 결과 - 다시 못 재면 이것이 끝이다
    rounds: Dict[str, int] = {}                  # 잠겨 다시 재기로 한 수
    looks: Dict[str, int] = {}                   # 경로가 안 보여 다시 보기로 한 수
    second: Set[str] = set()                     # 한 번 더 재기로 한 계정 (오류 · 까닭 없이 돌아옴)
    deaths: Dict[str, int] = {}                  # 갈래가 죽은 수
    unseen_waits = UNSEEN_WAITS[:1] if unseen_waits is None else unseen_waits
    last_death: Optional[BaseException] = None
    interrupted = False
    closing_at: Optional[float] = None           # 새로 걸지 않기 시작한 때

    def closing() -> bool:
        return should_stop() or past_deadline()

    def free() -> int:
        """지금 새 계정을 걸 수 있는 갈래 수 (안전장치가 줄였으면 그만큼 적다)."""

        return len(idle) if throttle is None else min(len(idle), int(throttle.allowed.value) - len(pending))

    def first(account) -> bool:
        return account.account_id not in after

    def again(account) -> bool:
        """앞 몫을 끝내 못 끝냈다 - 앞 몫이 다 끝난 뒤 처음처럼 한 번 더 잰다 (뒤 몫이 함께 돌 때만)."""

        if not after or not first(account) or account.account_id in had_chance or closing():
            return False
        had_chance.add(account.account_id)
        last_chance.append(account)
        logger.warning("%s 를 못 끝냈습니다 - 다른 프로젝트가 다 끝나면 한 번 더 잽니다", account.name)
        return True

    def start_ready() -> None:
        if last_chance and not any(first(account) for account in (
                *queue.waiting(), *(item[1] for item in later), *(item[1] for item in pending.values()))):
            for account in last_chance:
                for counts in (rounds, looks, deaths):
                    counts.pop(account.account_id, None)
                second.discard(account.account_id)
                queue.put_back(account)
            last_chance.clear()
        now = time.monotonic()
        for item in [item for item in later if item[0] <= now]:
            later.remove(item)
            _when, account, why = item
            if why == AGAIN_LOCK:
                number = rounds[account.account_id]
                lock_log.write(data_dir, lock_log.AGAIN, account=account.name,
                               seconds=LOCK_ROUND_WAITS[number - 1], round=number)
            queue.put_back(account)
        while free() > 0:
            # 안 보이는 경로를 다시 볼 것이면 남겨 두지 않는다 - 돌아온다는 보장이 없다
            soon = any(why != AGAIN_UNSEEN and first(account) for _when, account, why in later)
            account = queue.take(first_only=soon and free() == 1)
            if account is None:
                return
            lane = idle.pop(0)
            try:
                future = launch(lane, queue.turn(account), account)
            except Exception as exc:  # 프로세스를 못 띄웠다 (메모리 · 프로세스 수)
                future = concurrent.futures.Future()
                future.set_exception(exc)
            pending[future] = (lane, account)

    def once_more(account, outcome: Optional[AccountOutcome], why: str) -> bool:
        """이 실행 안에서 한 번 더 - 이미 그랬거나 끝나는 중이면 False."""

        if account.account_id in second or closing():
            return False
        second.add(account.account_id)
        if outcome is not None:
            kept[account.account_id] = outcome
        logger.warning("%s %s - 다른 계정을 다 건 뒤 한 번 더 잽니다", account.name, why)
        queue.put_back(account, last=True)
        return True

    def rest(wait: float, account, why: str) -> None:
        if wait:
            later.append((time.monotonic() + wait, account, why))
        else:
            queue.put_back(account, last=True)

    def finished(lane: int, account, future) -> None:
        nonlocal interrupted, last_death
        queue.done(account)
        idle.append(lane)
        idle.sort()
        try:
            outcome = future.result()
        except Exception as exc:  # 갈래 하나의 실패가 다른 갈래를 멈추지 않는다
            logger.exception("%s 를 재던 갈래가 멈췄습니다", account.name)
            if throttle is not None:
                throttle.clear(lane)
            if settled is not None:
                settled(lane, account, exc)
            last_death = exc
            count = deaths[account.account_id] = deaths.get(account.account_id, 0) + 1
            if count <= len(DEATH_WAITS) and not closing():
                wait = DEATH_WAITS[count - 1]
                logger.warning("%s 는 %s 새 갈래로 다시 잽니다 (%d/%d)", account.name,
                               f"{wait / 60:.0f}분 뒤" if wait else "다른 계정을 다 건 뒤", count, len(DEATH_WAITS))
                rest(wait, account, AGAIN_DEATH)
            else:
                again(account)
            return
        if settled is not None:
            settled(lane, account, None)
        if outcome is None or _outcome_interrupted(outcome):
            # 시작하기 전에(None) 또는 재다 물러났다. 시간창이 끝났거나 멈추라 한 것이 아니면 - 자식이 잠금 파일을 잠깐 못
            # 읽은 것 등이다 (2026-12-26). 그 계정을 이 밤에서 빼지 않는다.
            if once_more(account, outcome, "가 멈추라 하지 않았는데 돌아왔습니다") or outcome is None:
                return
        number = rounds.get(account.account_id, 0)
        if outcome.busy and number < len(LOCK_ROUND_WAITS):
            wait = LOCK_ROUND_WAITS[number]
            rounds[account.account_id] = number + 1
            kept[account.account_id] = outcome
            later.append((time.monotonic() + wait, account, AGAIN_LOCK))
            logger.warning("스캔 DB 가 잠겨 못 끝낸 %s 를 %.0f초 뒤 다시 잽니다 (%d/%d)", account.name, wait,
                           number + 1, len(LOCK_ROUND_WAITS))
            return
        if _failed(outcome) and once_more(account, outcome, "를 오류로 못 끝냈습니다"):
            return
        look = looks.get(account.account_id, 0)
        if _unseen(outcome) and look < len(unseen_waits) and not closing():
            looks[account.account_id] = look + 1
            kept[account.account_id] = outcome
            logger.warning("%s 의 경로가 안 보입니다 - %s 다시 봅니다 (%d/%d)", account.name,
                           f"{unseen_waits[look] / 60:.0f}분 뒤" if unseen_waits[look] else "다른 계정을 다 건 뒤",
                           look + 1, len(unseen_waits))
            rest(unseen_waits[look], account, AGAIN_UNSEEN)
            return
        if unfinished([account], [outcome]) and again(account):
            kept[account.account_id] = outcome
            return
        kept.pop(account.account_id, None)      # 결과가 나왔다 - 앞의 것은 버린다
        outcomes.append(outcome)
        interrupted = interrupted or _outcome_interrupted(outcome)
        if outcome.busy:
            lock_log.write(data_dir, lock_log.LEFT, account=account.name, account_id=account.account_id)
        elif number and outcome.baseline_status == DRAIN_DONE:
            lock_log.write(data_dir, lock_log.RECOVERED, account=account.name, account_id=account.account_id)

    def give_up() -> None:
        """갈래들이 끝내 안 돌아온다 (답 없는 저장소) - 놓는다. 재던 계정은 다음 실행이 잇는다."""

        nonlocal interrupted
        interrupted = True
        for lane, account in pending.values():
            logger.error("%s 를 재던 갈래가 %.0f분을 기다려도 돌아오지 않아 놓습니다 - 저장소가 답이 없습니다. "
                         "다음 실행이 잇습니다", account.name, (time.monotonic() - closing_at) / 60)
            kept.pop(account.account_id, None)
            outcomes.append(AccountOutcome(account_id=account.account_id, account_name=account.name,
                                           baseline_status=DRAIN_INTERRUPTED, baseline_generation=None, stuck=True))
            if abandon is not None:
                abandon(lane, account)
        pending.clear()

    while True:
        ending = closing()
        if not ending:
            closing_at = None
            start_ready()
        elif closing_at is None:
            closing_at = time.monotonic()
        more = not ending and (len(queue) or later or last_chance)
        if not pending:
            if not more or (hand_over and not len(queue)):
                break
            _sleep(LANE_POLL_SECONDS if len(queue) else min(
                LANE_POLL_SECONDS, max(0.0, min(item[0] for item in later) - time.monotonic())))
            continue
        if ending and time.monotonic() - closing_at >= (STOP_GRACE_SECONDS if should_stop() else LANE_GRACE_SECONDS):
            give_up()
            break
        # 자주 본다 - 안전장치가 갈래를 되돌렸거나, 다시 잴 때가 됐거나, 시간창이 끝났거나
        ready, _waiting = concurrent.futures.wait(
            list(pending), timeout=LANE_POLL_SECONDS, return_when=concurrent.futures.FIRST_COMPLETED)
        for future in [future for future in pending if future in ready]:     # 건 차례대로
            lane, account = pending.pop(future)
            finished(lane, account, future)

    handed = hand_over and not closing()
    for account_id, outcome in kept.items():     # 다시 잴 때가 오기 전에 시간창이 끝났다 - 다음 실행이 (또는 뒤 몫이) 잇는다
        outcomes.append(outcome)
        if outcome.busy and not handed:
            lock_log.write(data_dir, lock_log.LEFT, account=outcome.account_name, account_id=account_id)
    if accounts and last_death is not None and not outcomes and not handed:
        raise RuntimeError(f"갈래를 하나도 띄우지 못했습니다 - {type(last_death).__name__}: {last_death}") from last_death
    if interrupted or len(outcomes) < len(accounts):
        # 시작도 못 한 계정이 남았다면 완주가 아니다. 다음 실행이 이어받는다.
        return STATUS_STOPPED if should_stop() else STATUS_PAUSED
    return STATUS_COMPLETED


def _run_accounts_parallel(
    data_dir: Path,
    accounts: List[config_module.Account],
    settings: config_module.Settings,
    clock,
    should_stop,
    deadline_reached,
    top_level_lister,
    load,
    run_id: str,
    outcomes: List[AccountOutcome],
    active: _ActiveCounter,
    lanes: int,
    per_volume: int = 1,
    throttle: Optional["_Throttle"] = None,
    urgent: Collection[str] = (),
    unseen_waits: Optional[Sequence[float]] = None,
    hand_over: bool = False,
    after: Collection[str] = (),
) -> str:
    """갈래를 **스레드로** (`scan_in_processes` 를 끈 때 · 시험).

    ## 왜 연결을 계정마다 새로 여는가

    `sqlite3` 연결은 만든 스레드에서만 쓰는 것이 기본값이다
    (`check_same_thread`). 하나를 공유하려면 그 검사를 끄고 모든 호출을 직접
    직렬화해야 하는데, 그러면 병렬로 만든 의미가 절반 사라지고 잠금 버그의
    여지만 생긴다.

    ## 진행 표시에 대한 주의

    `set_current_target`은 "지금 이 경로"를 실행 행 하나에 적는다. 병렬에서는
    마지막에 쓴 스레드의 경로만 남으므로, 진행 화면에 보이는 경로는 **여럿 중
    하나**다. 표시용 정보라 틀려도 데이터에는 영향이 없지만, 그 화면을 보고
    "하나씩 돌고 있구나"라고 오해하지 않도록 표본의 `active_accounts`를 함께
    남긴다.
    """

    def work(lane: int, turn: int, account) -> Optional[AccountOutcome]:
        # 부하 안전장치 - 허용 수가 줄면 기다린다 (폴더 사이 · 걷던 자리, `loadwatch.VolumeGate`).
        gate = throttle.gate(account.name, should_stop, deadline_reached, lane, turn) if throttle else None
        ask = _gated(gate, should_stop)
        active.enter()
        try:
            # 차례를 기다리는 동안 시간창이 끝났을 수 있다.
            if ask() or deadline_reached():
                return None
            with scan_store.patient_session(data_dir) as worker_conn:
                return _process_account_safely(
                    worker_conn, data_dir, account, settings, clock, ask, deadline_reached,
                    top_level_lister, load, run_id, lane)
        finally:
            active.leave()
            if gate is not None:
                gate.release()

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=lanes, thread_name_prefix="smvwp-lane")
    try:
        return _run_lanes(data_dir, accounts, lanes, per_volume,
                          lambda lane, turn, account: pool.submit(work, lane, turn, account),
                          should_stop, deadline_reached, outcomes, throttle, urgent=urgent,
                          unseen_waits=unseen_waits, hand_over=hand_over, after=after)
    finally:
        pool.shutdown(wait=not any(outcome.stuck for outcome in outcomes))


# 자식 프로세스가 받은 세기 (`_child_init`) - 없으면 차례 없이 돈다.
_CHILD_THROTTLE: Optional[tuple] = None


def _child_init(allowed, turns, threads=None) -> None:
    global _CHILD_THROTTLE
    _CHILD_THROTTLE = (allowed, turns, threads)


# 부모가 죽은 뒤 갈래가 재던 것을 접기를 기다리는 한도 (초) - 넘으면 (답 없는 저장소) 그대로 나간다.
ORPHAN_SECONDS = 600.0
_PARENT_GONE = threading.Event()
_LANE_IDLE = threading.Event()        # 이 자식이 지금 재고 있지 않다
_LANE_IDLE.set()
_parent_watch: Optional[threading.Thread] = None


def _watch_parent() -> None:
    """자식 프로세스마다 하나 - 부모가 죽으면(메모리가 모자라 커널이 죽임 · kill) 재던 것을 접는 대로 나간다.

    풀의 자식은 부모가 사라진 줄 모르고 다음 일을 영영 기다린다 (CPython). 그런 밤마다 갈래 수만큼의 프로세스가 메모리를
    쥔 채 남았다 (2026-12-26 점검)."""

    import multiprocessing

    global _parent_watch
    parent = multiprocessing.parent_process()
    if parent is None or _parent_watch is not None:      # 부모와 같은 프로세스 (시험) · 이미 보고 있다
        return

    def watch() -> None:
        parent.join()
        _PARENT_GONE.set()                  # 재는 쪽이 듣고 접는다 (`_run_lane_job` 의 `lost`)
        _LANE_IDLE.wait(ORPHAN_SECONDS)
        os._exit(0)                         # 결과를 받을 이도, 다음 일을 줄 이도 없다

    _parent_watch = threading.Thread(target=watch, name="smvwp-parent", daemon=True)
    _parent_watch.start()


@dataclass
class _LaneJob:
    """자식 프로세스 하나가 맡는 계정. 자식에게 넘기므로 모두 값이다."""

    data_dir: str
    account: object
    settings: object
    run_id: str
    # 이때가 되면 물러난다 (현지 시각, None 이면 끝까지).
    deadline_at: Optional[datetime]
    parent_pid: int
    lane: int = 0
    turn: int = 1
    log_level: int = logging.INFO
    log_files: tuple = ()


def _child_logging(job: _LaneJob) -> None:
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(job.log_level)
    # 부모(`smvwp_cli.scan_logging`)와 같은 꼴에 어느 갈래인지만 더한다.
    form = logging.Formatter("%(asctime)s [갈래 " + str(job.lane + 1) + "] %(message)s", "%m-%d %H:%M:%S")
    stream = logging.StreamHandler()
    stream.setFormatter(form)
    # 경고·오류는 부모처럼 `[SM W-…]` 한 줄로 (`feedback`) - spawn 이라 새로 붙인다.
    from . import feedback

    feedback.install(tty=False)
    stream.addFilter(lambda record: not feedback.shows(record))
    root.addHandler(stream)
    for path in job.log_files:
        try:
            handler = logging.FileHandler(path, encoding="utf-8", errors="backslashreplace")
        except OSError:
            continue
        handler.setFormatter(form)
        root.addHandler(handler)


def _run_lane_job(job: _LaneJob) -> Optional[AccountOutcome]:
    """자식 프로세스에서 - 계정 하나. 시작하기 전에 멈출 때가 됐으면 None."""

    _child_logging(job)
    workflow.use(job.settings)          # 새 프로세스다 - 설정을 읽는 길을 지나지 않았다
    _on_the_side("부모 지켜보기", _watch_parent)
    data_dir = Path(job.data_dir)
    checked = {"at": None, "lost": False}

    def lost() -> bool:
        # 부모가 죽었으면 (cron 프로세스가 강제 종료) 멈춘다 - 잠금 없이 돌지 않게.
        if _PARENT_GONE.is_set() or os.getppid() != job.parent_pid:
            return True
        now = time.monotonic()
        if checked["at"] is None or now - checked["at"] >= CHILD_LOCK_CHECK_SECONDS:
            checked["at"] = now
            held = scan_lock.read_lock(data_dir)
            # 못 읽은 것(NFS 의 잠깐)은 잃은 것이 아니다 - 정말 없어졌을 때만
            checked["lost"] = held.run_id != job.run_id if held is not None else scan_lock.is_gone(data_dir)
        return checked["lost"]

    def should_stop() -> bool:
        return lost() or scan_lock.is_stop_requested(data_dir, job.run_id)

    if job.deadline_at is None:
        deadline_reached = lambda: False  # noqa: E731
    else:
        deadline_reached = lambda: datetime.now() >= job.deadline_at  # noqa: E731

    gate = None
    if _CHILD_THROTTLE is not None:
        allowed, turns, threads = _CHILD_THROTTLE
        gate = loadwatch.VolumeGate(job.account.name, allowed, turns, job.lane, job.turn,
                                    should_stop, deadline_reached, threads=threads)
    ask = _gated(gate, should_stop)
    load = loadstat.Accumulator()
    # 이 갈래가 지금 재는 곳 - 몇 초마다 `view/now/` 의 작은 파일로 (`scan_now`). 부모와 같은
    # 프로세스에서 불렸으면(시험) 부모의 판에 그대로 적는다 - 열면 부모 판을 닫는다.
    own_board = not scan_now.BOARD.active
    if own_board:
        _on_the_side("진행 보기", lambda: scan_now.BOARD.begin(
            data_dir, job.run_id, role=scan_now.ROLE_GROUP, reading=detail_scan.reading, group=job.account.name))
    _LANE_IDLE.clear()
    try:
        if ask() or deadline_reached():
            return None
        with scan_store.patient_session(data_dir) as conn:
            return _process_account_safely(
                conn, data_dir, job.account, job.settings, datetime.now, ask,
                deadline_reached, _default_top_level_lister, load, job.run_id, job.lane)
    finally:
        if gate is not None:
            gate.release()
        if own_board:
            _on_the_side("진행 보기", scan_now.BOARD.end)
        _LANE_IDLE.set()


def _deadline_at(settings, local_now: datetime, bypass_window: bool) -> Optional[datetime]:
    """`_deadline` 과 같은 때를 시각 하나로 (자식 프로세스에 넘긴다)."""

    start = settings.detail_scan_window_start_hour
    end = settings.detail_scan_window_end_hour
    weekend = scan_window.weekend_through(settings)
    if not bypass_window or scan_window.is_within_window(local_now, start, end, weekend):
        return scan_window.next_window_end(local_now, end, weekend, start)
    opens = local_now.replace(hour=start, minute=0, second=0, microsecond=0)
    if opens <= local_now:
        opens += timedelta(days=1)
    return opens


def _log_files() -> tuple:
    return tuple(
        handler.baseFilename for handler in logging.getLogger().handlers
        if isinstance(handler, logging.FileHandler)
    )


def _run_accounts_in_processes(
    data_dir: Path,
    accounts: List[config_module.Account],
    settings: config_module.Settings,
    run_id: str,
    deadline_at: Optional[datetime],
    should_stop,
    outcomes: List[AccountOutcome],
    active: _ActiveCounter,
    lanes: int,
    per_volume: int = 1,
    throttle: Optional[_Throttle] = None,
    urgent: Collection[str] = (),
    unseen_waits: Optional[Sequence[float]] = None,
    hand_over: bool = False,
    after: Collection[str] = (),
) -> str:
    """갈래를 **프로세스로** - 결과는 같은 DB 로.

    계정마다 **풀을 따로** 만들고 끝나면 거둔다. 예전에는 풀 하나에 다 넣어, 자식 하나가 죽으면(메모리 ·
    세그폴트 · kill) 풀이 깨져 **다른 갈래의 자식까지 모두** 거뒀다 - 도는 계정은 모두 '끝 기록 없음', 줄 선
    계정은 모두 '차례 전에 끝남' 이 되고 밤이 거기서 끝났다 (2026-12-18 사용자 "왜 끝 기록이 없는지 · 차례
    전에 끝난 이유는"). 죽은 계정 줄에는 까닭과 끝 코드를 남긴다 (`run_accounts.NOTE_LANE_DIED`)."""

    import multiprocessing

    context = multiprocessing.get_context("spawn")
    level = logging.getLogger().getEffectiveLevel()
    extra = {} if throttle is None else {"initializer": _child_init, "initargs": throttle.shared()}
    running: Dict[int, tuple] = {}      # 갈래 -> (풀, 그 프로세스들)

    def retire(lane: int, gently: bool, kill: bool = False) -> list:
        """그 갈래의 풀을 거둔다. 끝낸 자식(`gently`)은 제 발로 나가기를 잠깐 기다리고, 안 나가면(답 없는 저장소를 보던
        스레드가 남음) 또는 `kill` 이면 우리가 띄운 그 프로세스를 끝낸다. 예전에는 나갈 때까지 끝없이 기다렸다."""

        pool, processes = running.pop(lane, (None, []))
        if pool is None:
            return processes
        keeper = getattr(pool, "_executor_manager_thread", None)     # 자식이 나가면 끝나는 스레드 (CPython 의 속)
        pool.shutdown(wait=False, cancel_futures=True)
        if gently and keeper is not None:
            keeper.join(RETIRE_SECONDS)
            kill = kill or keeper.is_alive()
        if kill:
            for process in processes:
                try:
                    process.kill()
                except Exception:      # 이미 끝났다
                    logger.debug("갈래 프로세스를 끝내지 못했습니다", exc_info=True)
        return processes

    def launch(lane: int, turn: int, account) -> "concurrent.futures.Future":
        pool = concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=context, **extra)
        job = _LaneJob(
            data_dir=str(data_dir), account=account, settings=settings, run_id=run_id,
            deadline_at=deadline_at, parent_pid=os.getpid(), lane=lane, turn=turn, log_level=level,
            log_files=_log_files(),
        )
        running[lane] = (pool, [])
        future = pool.submit(_run_lane_job, job)
        active.enter()
        future.add_done_callback(lambda _done: active.leave())
        # 죽었을 때 끝 코드를 보려고 - 풀이 띄운 프로세스 (CPython 의 속, 없으면 모른다)
        running[lane] = (pool, list((getattr(pool, "_processes", None) or {}).values()))
        return future

    def settled(lane: int, account, exc: Optional[BaseException]) -> None:
        processes = retire(lane, gently=exc is None)
        if exc is not None:
            _lane_died(data_dir, run_id, account, exc, processes)

    def abandon(lane: int, account) -> None:
        retire(lane, gently=False, kill=True)
        _lane_died(data_dir, run_id, account, TimeoutError("시간창이 끝나고도 답이 없어 놓았습니다"))

    logger.info("계정 %d개를 %d갈래(프로세스)로 돌립니다 - 한 볼륨에 %d개까지", len(accounts), lanes, per_volume)
    try:
        return _run_lanes(data_dir, accounts, lanes, per_volume, launch, should_stop,
                          lambda: deadline_at is not None and datetime.now() >= deadline_at,
                          outcomes, throttle, settled, urgent, abandon, unseen_waits, hand_over, after)
    finally:
        for lane in list(running):
            retire(lane, gently=False)


def _exit_codes(processes) -> str:
    codes = []
    for process in processes or ():
        code = getattr(process, "exitcode", None)
        if code is not None:
            codes.append(str(code))
    return ",".join(codes)


def _lane_died(data_dir: Path, run_id: str, account, exc: BaseException, processes=()) -> None:
    """갈래 프로세스가 죽었다 - 그때 돌던 계정 줄에 까닭과 끝 코드.

    끝 코드: -9 는 kill (메모리가 모자라 커널이 죽였을 때도), -11 은 세그폴트."""

    run_accounts = scan_store.run_accounts
    codes = _exit_codes(processes)
    detail = f"exit {codes} · " if codes else ""
    detail += f"{type(exc).__name__}: {exc}"
    try:
        note = run_accounts.note_text(run_accounts.NOTE_LANE_DIED, detail)
        with scan_store.session(data_dir) as conn:
            run_accounts.set_note(conn, run_id, [account.account_id], note, only_status=run_accounts.RUNNING,
                                  ended_at=scan_store.utc_now_iso())
            # 띄우지도 못한 것 (메모리 부족 등) - 까닭이 없으면 화면이 '시간이 끝나 못 왔다' 고 한다
            run_accounts.set_note(conn, run_id, [account.account_id], note, only_status=run_accounts.PLANNED)
    except Exception:  # 기록을 못 해도 다른 갈래는 돈다
        logger.warning("갈래가 죽은 까닭을 밤 기록에 남기지 못했습니다", exc_info=True)


def _acquire_with_wait(
    data_dir: Path, triggered_by: str, wait_seconds: float, clock, poll_seconds: Optional[float] = None
) -> Optional[str]:
    """잠금을 잡는다. 이미 잡혀 있으면 `wait_seconds` 동안 기다려 본다.

    ## 왜 기다리는가

    낮에 사람이 GUI 에서 눌러 둔 스캔이 22:00 에도 돌고 있을 수 있다. 예전에는
    그때 cron 이 조용히 물러나고 **그날 밤이 통째로 날아갔다** - 로그에 한 줄
    남을 뿐이라 아무도 몰랐다.

    이제 낮 실행이 야간 창을 보고 스스로 물러나므로, 잠깐만 기다리면 자리가
    난다. 다만 즉시는 아니다 - 재고 있던 디렉터리를 마저 끝내고 멈추기
    때문이다. 그래서 기다린다.

    기다리는 동안 아무 일도 하지 않는다. 잠금 파일을 20초에 한 번 들여다보는
    것이 전부라 그 자체가 부담이 되지는 않는다.
    """

    deadline = time.monotonic() + max(0.0, wait_seconds)
    first = True
    while True:
        try:
            return scan_lock.acquire_lock(data_dir, triggered_by)
        except scan_lock.LockBusyError:
            if time.monotonic() >= deadline:
                return None
            if first:
                holder = scan_lock.read_lock(data_dir)
                logger.info(
                    "잠금을 쥔 실행이 있어 최대 %.0f분 기다립니다 (%s)",
                    wait_seconds / 60,
                    holder.triggered_by if holder else "알 수 없음",
                )
                first = False
        except OSError:
            # 22시 정각에 파일서버가 삐끗했다 - 예전에는 이 예외 하나로 그 밤이 통째로 없었다 (2026-12-26)
            if time.monotonic() >= deadline:
                raise
            logger.warning("잠금 파일을 만들지 못했습니다 - 다시 해 봅니다", exc_info=True)
        time.sleep(min(poll_seconds or LOCK_POLL_SECONDS, max(0.0, deadline - time.monotonic())))


def run_nightly_scan(
    data_dir: Path,
    config: config_module.AppConfig,
    triggered_by: str = "cron",
    bypass_window: bool = False,
    clock: Optional[Callable[[], datetime]] = None,
    top_level_lister: Optional[Callable[[str], List[str]]] = None,
    parallel_accounts: Optional[int] = None,
    baseline_warmup_seconds: float = BASELINE_WARMUP_SECONDS,
    lock_wait_seconds: float = 0.0,
    full_power: bool = False,
    only: Sequence[str] = (),
    lock_poll_seconds: Optional[float] = None,
) -> RunSummary:
    """야간 상세 스캔 한 번(하룻밤 분량)을 실행한다.

    `bypass_window=True`는 "터미널에서 직접 실행"(DESIGN.md 1부 3절의 의도적
    진단/복구 경로)에 해당 - 시간창 제한 없이 완료되거나 명시적 중지 요청이
    올 때까지 계속 처리한다.

    시간창 밖(낮)에 도는 실행은 **낮 방식**이다 (`full_power` 가 아니면): 갈래
    `daytime_parallel_volumes` 개, 순회 `daytime_walk_workers` 스레드, 폴더 예산 5분, 그리고 부하
    안전장치가 늘 선다 (`loadguard` - 걸리면 바로 멈추고 지켜본 뒤 낮춰 다시). 22시가 되면 밤
    실행에 넘긴다. 낮 cron 실행(`triggered_by="daytime"`)은 이번 하루에 이미 잰 계정을 건너뛴다.

    `only` 는 사람이 고른 계정 id 들 - 그것만 그 차례로 잰다 (백업 · 프로젝트를 가리지 않고, 오늘 이미 쟀어도 다시).
    밤 시간창 안에서 고르면 그것을 먼저 재고 나머지 계정도 평소처럼 잇는다.

    `clock`/`top_level_lister`를 주입할 수 있게 해서, 테스트가 실제 벽시계나
    실제 파일시스템 없이도 전체 흐름(시간창 초과로 중단 -> 다음 호출에서
    재개 등)을 검증할 수 있게 했다.
    """

    # 시계·목록을 넣어 준 실행(시험)은 한 프로세스 안에서 돈다 - 자식에게는 못 넘긴다.
    in_processes = (bool(getattr(config.settings, "scan_in_processes", False))
                    and clock is None and top_level_lister is None)
    clock = clock or datetime.now
    top_level_lister = top_level_lister or _default_top_level_lister
    settings = config.settings

    local_now = clock()
    if not bypass_window and not scan_window.is_within_window(
        local_now, settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour,
        scan_window.weekend_through(settings),
    ):
        return RunSummary(started=False, status=STATUS_NOT_STARTED, reason="야간 시간창이 아닙니다")
    day_cron = triggered_by == TRIGGER_DAYTIME
    if day_cron and not getattr(settings, "daytime_scan", False):
        return RunSummary(started=False, status=STATUS_NOT_STARTED,
                          reason="낮 스캔이 꺼져 있습니다 (설정 daytime_scan)")
    daytime = _is_daytime(settings, local_now, bypass_window) and not full_power
    if day_cron and not daytime:
        return RunSummary(started=False, status=STATUS_NOT_STARTED,
                          reason="밤 시간창입니다 - 밤 실행이 맡습니다")
    if day_cron:
        # 부하 시험이 도는 동안은 그 시각을 건너뛴다 - 시험이 낮 스캔과 부딪혀 멈추지 않게
        # (2026-12-13, `loadtest_mark`). 다음 정시에 다시 뜬다.
        testing = loadtest_mark.running(data_dir)
        if testing is not None:
            return RunSummary(started=False, status=STATUS_NOT_STARTED,
                              reason="부하 시험이 도는 중이라 이번 시각은 건너뜁니다 ("
                                     + loadtest_mark.describe(testing) + ")")
    # 상세 스캔 상태 파일의 지문은 사람의 설정으로 낸다 (`scan_view`). 낮 설정으로 바꾼 것으로
    # 쓰면 창이 '다른 계정 설정' 으로 버리고, 낮 스캔 내내 5초마다 NFS 위 DB 를 열었다.
    own_config = config
    if daytime:
        settings = day_settings(settings)
        config = config_module.AppConfig(settings=settings, accounts=config.accounts)
        # 낮도 갈래마다 프로세스로 (`scan_in_processes`) - 부하 시험이 잰 세기(갈래 = 프로세스)와 같게.
        # 예전에는 쉬기(`DayGate`)가 한 프로세스에서만 들어 낮은 늘 한 프로세스였다 - 낮 7x8 이 시험의
        # 7프로세스가 아니라 한 프로세스 56스레드(GIL - 1코어 남짓)로 돌았다. 이제 안전장치는 공유 값이라
        # 자식도 듣는다 (2026-12-16).
    if day_cron:
        # 매시 뜬다 - 이번 하루에 잴 것이 없으면 잠금도 보고서도 건드리지 않고 물러난다.
        # 담기는 위치가 없는 백업 계정은 재지 않는다 (`scan_roots`) - 그것 때문에 매시 빈 실행을 열지 않게.
        remaining, _done = _skip_done_tonight(
            data_dir, [account for account in config_module.enabled_accounts(config)
                       if scan_roots(account) != []], local_now, settings)
        if not remaining:
            return RunSummary(started=False, status=STATUS_NOT_STARTED,
                              reason="이번 하루에 잴 계정을 다 쟀습니다 - 22시 밤 실행까지 쉽니다")

    asked, enabled = list(dict.fromkeys(only)), {account.account_id for account in config_module.enabled_accounts(config)}
    only = [account_id for account_id in asked if account_id in enabled]
    if asked and not only:
        return RunSummary(started=False, status=STATUS_NOT_STARTED,
                          reason="고른 계정이 스캔하는 계정 목록에 없습니다 (계정 관리에서 꺼져 있거나 뺀 계정)")

    # `--parallel`이 설정값을 이긴다. 설정은 "평소 이렇게 돈다"이고 명령줄
    # 인자는 "이번엔 이렇게 돌려 보겠다"라, 실측을 하려면 후자가 이겨야 한다.
    # 값을 안 주면 이 밤이 주말 밤인지에 따라 평일값/주말값이 갈린다.
    # 판정은 `--parallel` 여부와 무관하게 항상 한다. `weekend_night`은 "몇 개로
    # 돌았나"가 아니라 "어떤 밤이었나"를 기록하는 값이라, 사람이 값을 지정한
    # 실행에서도 사실대로 남아야 나중에 비교가 된다.
    resolved, weekend_night = resolve_parallel_accounts(local_now, settings)
    if daytime:
        resolved = int(getattr(settings, "daytime_parallel_volumes", 1))
    if parallel_accounts is None:
        parallel_accounts = resolved
    parallel_accounts = max(1, min(16, int(parallel_accounts)))

    run_id = _acquire_with_wait(data_dir, triggered_by, lock_wait_seconds, clock, lock_poll_seconds)
    if run_id is None:
        existing = scan_lock.read_lock(data_dir)
        holder = (
            f" (run_id={existing.run_id}, {existing.triggered_by}, "
            f"장비={existing.host or scan_lock.this_host()})"
            if existing else ""
        )
        return RunSummary(
            started=False,
            status=STATUS_NOT_STARTED,
            reason=f"이미 실행 중인 스캔이 있어 시작하지 못했습니다{holder}",
        )

    day_stats: dict = {}
    keeper = _LockKeeper(data_dir, run_id)
    # 창이 DB 대신 읽는 상세 스캔 상태 파일을 도는 동안 몇십 초마다 (`scan_view`).
    viewer = _ViewKeeper(data_dir, own_config)
    try:
        # 스레드를 못 띄워도 돈다 - 잠금은 갈래들이 물을 때마다도 갱신한다 (`_LockKeeper.lost`)
        _on_the_side("잠금 갱신", keeper.start)
        _on_the_side("상세 스캔 상태 파일", viewer.start)
        status, outcomes, effective_parallel = _scan_under_lock(
            data_dir,
            config,
            run_id,
            triggered_by,
            local_now,
            bypass_window,
            clock,
            top_level_lister,
            parallel_accounts,
            baseline_warmup_seconds,
            weekend_night,
            lock_lost=keeper.lost,
            in_processes=in_processes,
            daytime=daytime,
            skip_done=day_cron,
            day_stats=day_stats,
            only=only,
        )
    finally:
        keeper.stop()
        viewer.stop()
        # 무엇이 실패해도 잠금은 푼다. 예전에는 이 줄이 실행 기록을 마무리하는
        # 일(`finish_run` 등) 뒤에 있어, 거기서 예외가 나면(NFS 위의 "database
        # is locked" 같은) 여기까지 오지 못했다. cron 실행이면 프로세스가
        # 끝나며 낡은 잠금으로 판정되지만, **창 안에서 돈 실행은 창이 살아 있는
        # 한 '실행 중'으로 남아** 그 창도 그날 밤 cron 도 스캔을 시작하지
        # 못했다 (`scan_lock` 은 pid 로 살아 있는지 본다).
        _on_the_side("잠금 풀기", lambda: scan_lock.release_lock(data_dir, run_id))

    # 아래 후처리는 모두 "이미 저장된 스캔 결과"를 소비하기만 한다. 여기서
    # 실패해도 스캔 자체의 성패를 뒤집지 않는다.
    #
    # **시작 시각이 아니라 끝난 시각을 넘긴다.** 야간 스캔은 자정을 넘어가므로
    # 둘은 다른 날이다. 시작 시각(목요일 22:00)으로 보고서 날짜를 매기면 그
    # 결과가 목요일자 파일에 들어가는데, 정작 그것을 읽는 사람은 금요일 아침에
    # 금요일자 보고서를 연다 - 리소스 수치가 통째로 안 보인다.
    # 알림도 마찬가지다: 06:00에 나가는 알림에 22:00 시각을 찍으면 8시간 묵은
    # 것으로 보이고 cooldown 계산도 그만큼 어긋난다.
    # (주말 밤 판정이 '끝나는 아침'을 보는 것과 같은 이유다.)
    # 시계에는 시간대가 없다 - 붙여서 넘긴다. 글로 남은 시각은 UTC 로 읽혀, 그대로 넘기던 때에는 보고서와
    # 알림의 시각이 아홉 시간 밀렸다 (2027-01-02).
    finished_at = clock().astimezone()
    # 하나가 실패해도 나머지는 한다 - 요약 하나를 못 쓴 것으로 보고서까지 안 나오지 않게.
    _on_the_side("급증 알림", lambda: _notify_growth(data_dir, config, outcomes, finished_at))
    _on_the_side("옛 이름 목록 정리", lambda: _prune_orphan_search_indexes(data_dir, config))
    _on_the_side("상세 스캔 요약", lambda: _save_summaries(data_dir, config))
    _on_the_side("한 바퀴 기록", lambda: _advance_pass(data_dir, config))
    _on_the_side("상세 스캔 상태 파일", lambda: _write_scan_view(data_dir, own_config))
    _on_the_side("지난밤 파일", lambda: night_view.write_quietly(data_dir))
    _on_the_side("헬스체크", lambda: _save_health(data_dir, config))
    _on_the_side("보고서", lambda: _generate_reports(data_dir, config, finished_at))
    return RunSummary(
        started=True,
        status=status,
        run_id=run_id,
        accounts=outcomes,
        parallel_accounts=effective_parallel,
        weekend_night=weekend_night,
        daytime=daytime,
        picked=len(only),
        guard_holds=day_stats.get("holds", 0),
        guard_held_seconds=day_stats.get("held_seconds", 0.0),
        guard_steps_down=day_stats.get("steps_down", 0),
        guard_lowest=day_stats.get("lowest", ""),
        guard_top=day_stats.get("top", ""),
    )


def _on_the_side(what: str, call: Callable[[], object], default=None):
    """덤 하나 - 부하 기록 · 진행 판 · 안전장치가 재는 것 · 끝난 뒤의 요약. 실패해도 스캔은 돈다 (까닭은 로그에).

    예전에는 이 가운데 하나가 예외를 내면 (`can't start new thread`, NFS 의 EIO) 계정을 하나도 못 재고 그 밤이 끝났다
    (2026-12-26 점검)."""

    try:
        return call()
    except Exception:
        logger.warning("%s - 실패했지만 스캔은 그대로 돕니다", what, exc_info=True)
        return default


def _write_scan_view(data_dir: Path, config, cache: Optional[dict] = None) -> None:
    """상세 스캔 상태 파일을 쓴다. 실패해도 창이 DB 에서 읽을 뿐이다."""

    from . import scan_view

    try:
        scan_view.write(data_dir, config, cache=cache)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("상세 스캔 결과 파일을 쓰지 못했습니다 (창은 DB 에서 읽습니다)")


# 최근 이레의 실행 파일(`night_view`)은 상태 파일보다 드물게 - 이만큼에 한 번 (30초 x 4 = 2분).
NIGHTS_EVERY = 4


class _ViewKeeper:
    """스캔이 도는 동안 `scan_view.WRITE_EVERY_SECONDS` 마다 상세 스캔 상태 파일을 쓴다.

    창은 스캔 중 5초마다 상태를 묻는데, 이제 DB 가 아니라 이 파일을 읽는다 - 창 여럿이
    NFS 위 DB 를 5초마다 여는 대신 스캔이 30초에 한 번 쓴다."""

    def __init__(self, data_dir: Path, config):
        from . import scan_view

        self._data_dir = data_dir
        self._config = config
        self._interval = scan_view.WRITE_EVERY_SECONDS
        # 끝낸 바퀴에 매인 값 (계정마다의 요약 · 지난 바퀴의 폴더마다 든 시간) - 30초마다 다시 읽지 않게
        self._cache: dict = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="smvwp-scan-view", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        # 시작하자마자 한 번 - '지금 도는 중' 이 창에 바로 보이게. 실행 줄은 조금 뒤에 생기므로 그 파일은 둘째부터.
        for count in itertools.count():
            _write_scan_view(self._data_dir, self._config, self._cache)
            if count % NIGHTS_EVERY == 1:
                night_view.write_quietly(self._data_dir)
            if self._stop.wait(max(self._interval, 0.05)):
                return


class _LockKeeper:
    """잠금을 쥔 동안 잠금 파일 시각을 갱신하고, 잠금을 잃었는지 알려 준다.

    다른 장비는 pid 로 우리가 살아 있는지 알 수 없어 이 시각을 본다
    (`scan_lock.FOREIGN_STALE_SECONDS`). 갱신은 따로 도는 스레드가 하므로
    체크포인트 하나가 15분 걸려도 밀리지 않는다. 잃었는지는 그 사이에도 물을 수
    있다 - `lost()` 는 주기가 지났으면 그 자리에서 다시 본다."""

    def __init__(self, data_dir: Path, run_id: str):
        self._data_dir = data_dir
        self._run_id = run_id
        self._interval = scan_lock.HEARTBEAT_SECONDS
        self._checked = time.monotonic()
        self._lost = False
        self._guard = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, name="smvwp-scan-lock", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _beat(self) -> None:
        while not self._stop.wait(max(self._interval, 0.05)):
            self.lost()

    def lost(self) -> bool:
        with self._guard:
            if self._lost:
                return True
            now = time.monotonic()
            if now - self._checked < self._interval:
                return False
            self._checked = now
            if not scan_lock.touch(self._data_dir, self._run_id):
                self._lost = True
                logger.warning(
                    "스캔 잠금을 잃었습니다 (run_id=%s) - 다른 실행과 겹쳐 돌지 않도록 멈춥니다",
                    self._run_id,
                )
            return self._lost


def lane_room(accounts, per_volume: int = 1) -> int:
    """함께 돌 수 있는 갈래 수 - 볼륨마다 `per_volume` 와 그 볼륨 계정 수 중 작은 것의 합."""

    per_volume = max(1, int(per_volume))
    return sum(min(per_volume, len(volume)) for volume in group_accounts_by_volume(accounts))


def night_per_volume(settings, daytime: bool, weekend_night: bool = False) -> int:
    """한 볼륨에서 함께 도는 계정 수 - 밤 · 주말 · 공휴일은 설정(`night_volume_accounts`), 평일 낮은 하나.

    판 .23.3 까지는 주말 · 공휴일도 하나였다 - 볼륨이 셋이면 7갈래를 적어 두어도 셋만 돌았다 (2026-12-24
    사용자 "동일 파일서버라고 동시에 안 돌린 건가"). 2026-12-20 결정이 "금 22시 ~ 월 06시는 평일 밤처럼" 이다.
    주말에 출근한 사람의 부하는 안전장치가 본다 (`loadguard` - 사람이 일하는 시각의 남 CPU)."""

    if daytime:
        return 1
    return max(1, int(getattr(settings, "night_volume_accounts", 1)))


def plan_lanes(accounts, parallel_accounts: int, per_volume: int = 1) -> int:
    """이 계정들을 **실제로** 몇 갈래로 도나 (1 = 하나씩).

    `parallel_accounts` 는 상한이다 - 계정이 전부 한 볼륨에 있으면 상한이 7이어도 `per_volume` 갈래다. 기록에
    남기는 것도 이 값이다: 설정값을 남기면 "동시 7일 때 부하가 이랬다"고 잘못 읽는다."""

    return max(1, min(int(parallel_accounts), lane_room(accounts, per_volume)))


# 스캔 중 서버 표본(부하 한 줄)의 간격. 프로세스 목록까지 뜨는 표본이라 30초 표본보다
# 드물게 - 1분이면 사람이 터미널을 보며 따라가기에 충분하다.
LIVE_SAMPLE_SECONDS = 60.0
# 스캔 중 표본을 DB 로 보내는 간격 (`_LoadSaver`).
LOAD_SAVE_SECONDS = 300.0


class _LoadSaver:
    """몇 분마다 그사이 표본을 DB 로 - 긴 실행 중에도 '서버 부하' 창과 `load` 가 본다."""

    def __init__(self, data_dir: Path, run_id: str, interval: float = LOAD_SAVE_SECONDS):
        self._data_dir = data_dir
        self._run_id = run_id
        self._interval = interval
        self._last = time.monotonic()
        self.recorder = None

    def maybe(self) -> None:
        if self.recorder is None or time.monotonic() - self._last < self._interval:
            return
        self._last = time.monotonic()
        try:
            with scan_store.session(self._data_dir) as conn:
                _save_samples(conn, self._run_id, self.recorder)
        except Exception:  # 측정 기록 실패가 스캔을 막지 않는다 - 끝날 때 다시 보낸다
            logger.warning("스캔 중 부하 표본을 저장하지 못했습니다 (끝날 때 다시)", exc_info=True)


def _save_samples(conn, run_id: str, recorder) -> None:
    snapshots, servers = recorder.take_unsaved()
    try:
        scan_store.save_load_samples(conn, run_id, snapshots)
        for server_sample in servers:
            scan_store.save_server_sample(
                conn, server_sample, source=scan_store.SOURCE_SCAN, run_id=run_id
            )
    except Exception:
        # 못 보냈으면 다음에 다시 보내게 되돌린다.
        with recorder._lock:
            recorder._saved -= len(snapshots)
            recorder._saved_server -= len(servers)
        raise


def _new_recorder(settings, load, active, on_server_sample=None,
                  account_paths: Optional[List[str]] = None) -> "loadstat.Recorder":
    """체크포인트 주기와 별개로 **일정 시간마다** 시스템 전체 리소스를 찍는 기록기.

    체크포인트 하나가 15분까지 갈 수 있어, 그 안에서 부하가 어떻게 움직였는지는
    주기 표본이 아니면 볼 수 없다. 같은 시각에 서버에서 **무엇이** 돌았는지도 함께
    남긴다 - 부하 숫자만 있으면 "스캔 때문에 바빴나, 원래 바빴나"를 나중에 가릴 수 없다.
    """

    server_monitor = (
        servermon.ServerMonitor(with_cmdline=settings.record_process_cmdline, account_paths=account_paths)
        if servermon.procstat.available()
        else None
    )
    return loadstat.Recorder(
        interval_seconds=settings.load_sample_interval_seconds,
        accumulator=load,
        active_accounts=active,
        server_monitor=server_monitor,
        server_interval_seconds=LIVE_SAMPLE_SECONDS,
        on_server_sample=on_server_sample,
    )


def _deadline(settings, local_now: datetime, bypass_window: bool,
              clock: Callable[[], datetime]) -> Callable[[], bool]:
    """이 실행이 물러나야 할 때를 묻는 함수."""

    if not bypass_window:
        window_end = scan_window.next_window_end(
            local_now, settings.detail_scan_window_end_hour, scan_window.weekend_through(settings),
            settings.detail_scan_window_start_hour)
        return lambda: clock() >= window_end
    # 낮에 손으로 시작한 스캔은 시간창을 무시하고 돈다. 그런데
    # **야간 창이 열리면 물러나야 한다** - 안 그러면 22:00 에 뜬 cron 이
    # 잠금을 못 잡고 그날 밤이 통째로 날아간다. 사람이 낮에 눌러 둔 것
    # 하나가 밤 전체를 먹는 셈이다.
    #
    # 물러나도 잃는 것은 없다. 진행한 체크포인트는 이미 저장돼 있고,
    # 곧이어 뜨는 야간 실행이 거기서 이어받는다.
    night_start = settings.detail_scan_window_start_hour
    night_end = settings.detail_scan_window_end_hour
    weekend = scan_window.weekend_through(settings)
    if scan_window.is_within_window(local_now, night_start, night_end, weekend):
        # 야간 창 **안에서** 시작한 수동 실행은 양보할 상대가 없다 - 이것이 곧 그날 밤의 실행이다. 창이 닫히면
        # 밤 실행처럼 멈춘다 (2026-12-24 - 예전에는 끝까지 돌아, 밤 세기 그대로 평일 낮에 들어섰다).
        window_end = scan_window.next_window_end(local_now, night_end, weekend, night_start)
        return lambda: clock() >= window_end
    return lambda: scan_window.is_within_window(clock(), night_start, night_end, weekend)


def _save_run_load(conn, run_id: str, recorder, settings) -> None:
    """실행이 끝난 뒤 리소스 표본을 남긴다 - 실패해도 스캔을 실패로 만들지 않는다."""

    try:
        # 도는 동안 이미 보낸 것(`_LoadSaver`)은 빼고 남은 것만.
        if recorder is not None:
            _save_samples(conn, run_id, recorder)
        scan_store.prune_load_samples(conn, settings.load_sample_retention_days)
        # 스캔 중 표본은 촘촘해서 금방 쌓인다 - 상시 표본보다 짧게 둔다.
        scan_store.prune_server_samples(
            conn,
            settings.load_sample_retention_days,
            source=scan_store.SOURCE_SCAN,
        )
    except Exception:  # pragma: no cover - 측정 기록 실패가 스캔을 실패로 만들지 않는다
        sqlite_db.let_go(conn)
        logger.exception("리소스 표본 저장 실패")


def _ready_the_db(data_dir: Path, config: config_module.AppConfig) -> None:
    """차례를 정하기 전에 지난 기록을 채우고, 재지 않을 것을 걷어 낸다. 실패해도 밤은 돈다."""

    # 여기부터 차례를 정할 때까지는 아직 아무 계정도 걸지 않았다 - DB 가 잠깐 잠긴 것으로 밤을 잃지 않게 기다린다.
    # 이 규칙 전에 끝난 스캔에는 그때의 사용량이 없다 - 순서를 정하기 전에 채운다.
    try:
        backfill_scan_usage(data_dir, config)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("스캔 때의 사용량을 채우지 못했습니다 (순서는 오래된 순으로 돕니다)")
    try:
        fill_recent(data_dir, config)
    except Exception:
        logger.exception("최근 늘어난 곳을 지난 기록으로 채우지 못했습니다 (바퀴 끝마다는 그대로 남깁니다)")
    # 예전 규칙으로 잰 스냅샷 폴더 - 깔린 체크포인트까지 걷어내야 이 밤에 다시 안 잰다.
    _drop_snapshot_records(data_dir, config)


class _Chosen(NamedTuple):
    """이 밤에 잴 계정 (`_choose_accounts`)."""

    ranked: list                 # `_fair_plan` 의 (계정, 뒤 몫인가, 까닭) - 기록할 때 쓴다
    accounts: list               # 잴 것, 도는 차례대로
    skipped: List[AccountOutcome]
    deferred_ids: Set[str]       # 뒤 몫인 계정
    urgent: Set[str]             # 차례를 앞당긴 계정
    rootless: list               # 담기는 위치가 없어 안 재는 백업 계정


def _choose_accounts(data_dir: Path, config: config_module.AppConfig, local_now: datetime, *, daytime: bool,
                     skip_done: bool, only: Sequence[str]) -> _Chosen:
    """누구를 어느 차례로 잴지. `skip_done` 이면 이 밤에 이미 끝낸 계정은 뺀다."""

    settings = config.settings
    # 낮은 백업 위주, 밤은 프로젝트 위주 (2026-12-13) - 몫이 아닌 계정은 뒤 몫이다
    # (`scan_order` 의 '낮은 백업 위주').
    urgent: set = set()
    ranked = sqlite_db.patiently(lambda: _fair_plan(
        data_dir, config_module.enabled_accounts(config), settings, local_now,
        later=off_shift(daytime), strict=strict_shift(daytime, settings), urgent=urgent,
    ), data_dir)
    skipped: List[AccountOutcome] = []
    if only:
        # 사람이 고른 계정 (2026-12-24 "타겟을 잡아서 실행하게") - 고른 차례로, 몫(백업 · 프로젝트)을 가리지 않고.
        # 낮이면 그것만. 밤 시간창 안이면 그것을 먼저 재고 나머지도 평소처럼 - 밤을 고른 것만으로 끝내지 않게.
        ranked, rest = picked_first(ranked, only), [row for row in ranked if row[0].account_id not in set(only)]
        urgent.update(account.account_id for account, _later, _reason in ranked)
        if _within_window(settings, local_now):
            waiting, skipped = _skip_done_tonight(data_dir, [row[0] for row in rest], local_now, settings)
            keep = {account.account_id for account in waiting} | {item.account_id for item in skipped}
            ranked += [row for row in rest if row[0].account_id in keep]
    accounts = [account for account, _later, _reason in ranked]
    deferred_ids = {account.account_id for account, later, _reason in ranked if later}
    if only:
        done = {item.account_id for item in skipped}
        accounts = [account for account in accounts if account.account_id not in done]
    elif skip_done:
        accounts, skipped = _skip_done_tonight(data_dir, accounts, local_now, settings)
    # 담기는 위치를 적지 않은 백업 계정은 재지 않는다 (`scan_roots`) - 홈이 계정 설정에서 적으라고 알린다.
    rootless = [account for account in accounts if scan_roots(account) == []]
    if rootless:
        accounts = [account for account in accounts if scan_roots(account) != []]
        skipped += [AccountOutcome(account_id=account.account_id, account_name=account.name,
                                   baseline_status=BASELINE_SKIPPED, baseline_generation=0)
                    for account in rootless]
        logger.info("담기는 위치가 없는 백업 계정 %d개는 재지 않습니다 (계정 설정에서 적으세요): %s",
                    len(rootless), ", ".join(account.name for account in rootless[:5]))
    return _Chosen(ranked, accounts, skipped, deferred_ids, urgent, rootless)


def _arrange(accounts: list, deferred_ids: Set[str], parallel_accounts: int, per_volume: int,
             daytime: bool) -> "tuple[list, list, List[int], Set[str]]":
    """`(몫, 도는 묶음, 묶음마다 갈래 수, 앞 몫이 비운 갈래를 받을 계정)`."""

    phases = shift_phases(accounts, deferred_ids)
    lane_counts = [plan_lanes(phase, parallel_accounts, per_volume) for phase in phases]
    # 밤 - 두 몫이 한 줄에 선다. 프로젝트가 비운 갈래를 백업이 바로 받는다 (2026-12-30 사용자 "프로젝트 계정 한 라인
    # 끝나면 바로 시작하면 되지 왜 다 끝날 때까지 기다리는가"). 갈래가 하나면 저절로 프로젝트 다음에 백업이다.
    # 낮은 그대로 백업이 다 끝나야 프로젝트 - 사람이 일하는 볼륨이라 갈래가 비었다고 더 걸지 않는다.
    after: Set[str] = set()
    turns = [list(phase) for phase in phases]
    if len(phases) > 1 and not daytime and plan_lanes(accounts, parallel_accounts, per_volume) > 1:
        after = {account.account_id for account in phases[1]}
        turns = [phases[0] + phases[1]]
        lane_counts = [plan_lanes(turns[0], parallel_accounts, per_volume)]
    return phases, turns, lane_counts, after


def _new_guard(data_dir: Path, config: config_module.AppConfig, run_id: str, clock: Callable[[], datetime],
               parallel: int, walk_threads: int, *, daytime: bool, weekend_night: bool, processes: bool):
    """`(조절기, 안전장치, 재는 고리)` - 밤 안전장치를 껐으면 셋 다 None."""

    settings = config.settings
    # 부하 안전장치 (2026-12-16) - 10초마다 부하 시험과 같은 기준으로 재고, 걸리면 바로 멈춰 1분 지켜본 뒤
    # 한 단계 낮춰 다시 건다 (`loadguard`). 낮은 늘, 밤 · 주말은 설정 `night_load_guard` 로.
    throttle: Optional[_Throttle] = None
    guard: Optional[loadguard.LoadGuard] = None
    guard_loop: Optional[loadguard.GuardLoop] = None
    if daytime or getattr(settings, "night_load_guard", True):
        throttle = _Throttle(parallel, processes=processes,
                             threads=walk_threads)

        def on_level(lanes: int, threads: int, throttle=throttle) -> None:
            throttle.set_level(lanes, threads)
            scan_now.BOARD.update(allowed=int(lanes))   # 진행 보기의 '지금 허용'

        guard = loadguard.LoadGuard(
            parallel, walk_threads, settings, mode=mode_of(daytime, weekend_night),
            daytime=daytime, day_hours=None if daytime else working_hours(settings, clock),
            on_level=on_level, journal=loadguard.Journal(data_dir, run_id))
        meter = _on_the_side("안전장치가 재는 것", lambda: _new_guard_meter(
            [account.path for account in config_module.enabled_accounts(config)]))
        if meter is not None:
            guard_loop = loadguard.GuardLoop(
                guard, meter, on_sample=lambda current: scan_now.BOARD.update(guard=current.board()))
    return throttle, guard, guard_loop


def _run_phase(data_dir: Path, phase: list, lanes: int, outcomes: List[AccountOutcome], *, settings, run_id: str,
               clock, should_stop, deadline_reached, deadline_at, in_processes: bool, top_level_lister, load, active,
               per_volume: int, throttle, urgent, unseen_waits, hand_over: bool, after) -> str:
    """한 묶음을 돈다 - 갈래가 여럿이면 프로세스나 스레드로, 하나면 차례로. 결과는 `outcomes` 에 쌓인다."""

    if lanes > 1 and in_processes:
        return _run_accounts_in_processes(
            data_dir, phase, settings, run_id,
            deadline_at, should_stop,
            outcomes, active, lanes, per_volume, throttle=throttle, urgent=urgent,
            unseen_waits=unseen_waits, hand_over=hand_over, after=after,
        )
    elif lanes > 1:
        return _run_accounts_parallel(
            data_dir,
            phase,
            settings,
            clock,
            should_stop,
            deadline_reached,
            top_level_lister,
            load,
            run_id,
            outcomes,
            active,
            lanes,
            per_volume,
            throttle=throttle,
            urgent=urgent,
            unseen_waits=unseen_waits,
            hand_over=hand_over,
            after=after,
        )
    else:
        # 하나씩 돌 때도 안전장치는 듣는다 - 멈춤과 스레드 수 (1x8 -> 1x4 -> …).
        volume_gate = throttle.gate("상세 스캔", should_stop, deadline_reached) \
            if throttle is not None else None
        try:
            return _run_accounts_serial(
                data_dir,
                phase,
                settings,
                clock,
                _gated(volume_gate, should_stop),
                deadline_reached,
                top_level_lister,
                load,
                run_id,
                outcomes,
                active,
            )
        finally:
            if volume_gate is not None:
                volume_gate.release()


def _scan_under_lock(
    data_dir: Path,
    config: config_module.AppConfig,
    run_id: str,
    triggered_by: str,
    local_now: datetime,
    bypass_window: bool,
    clock: Callable[[], datetime],
    top_level_lister: Callable[[str], List[str]],
    parallel_accounts: int,
    baseline_warmup_seconds: float,
    weekend_night: bool,
    lock_lost: Callable[[], bool] = lambda: False,
    in_processes: bool = False,
    daytime: bool = False,
    skip_done: bool = False,
    day_stats: Optional[dict] = None,
    only: Sequence[str] = (),
) -> "tuple[str, List[AccountOutcome], int]":
    """잠금을 쥔 채 하는 일 - 계정을 돌고 실행 기록을 마무리한다.

    `(상태, 계정별 결과, 실제로 동시에 돈 수)` 를 돌려준다. 잠금은 부르는 쪽
    (`run_nightly_scan`)이 푼다 - 여기서 무엇이 터져도 풀려야 하기 때문이다.
    """

    settings = config.settings
    workflow.use(settings)
    scan_lock.clear_stop_request(data_dir)

    _ready_the_db(data_dir, config)
    chosen = _choose_accounts(data_dir, config, local_now, daytime=daytime, skip_done=not bypass_window or skip_done,
                              only=only)
    ranked, accounts, skipped = chosen.ranked, chosen.accounts, chosen.skipped
    per_volume = night_per_volume(settings, bool(daytime), bool(weekend_night))
    phases, turns, lane_counts, after = _arrange(accounts, chosen.deferred_ids, parallel_accounts, per_volume, daytime)
    # 기록 · 세기는 두 몫 가운데 많이 동시에 도는 쪽으로 (몫마다 갈래 수가 다를 수 있다).
    effective_parallel = max(lane_counts or [1])
    any_parallel = effective_parallel > 1
    if len(phases) > 1:
        logger.info(SHIFT_LOG, "백업" if daytime else "프로젝트", len(phases[0]),
                    "프로젝트" if daytime else "백업", len(phases[1]),
                    "빈 갈래가 나면 바로" if after else "남은 시간이 있으면")

    _engine, _checkpoints, walk_threads = _engine_plan(settings)
    throttle, guard, guard_loop = _new_guard(
        data_dir, config, run_id, clock, effective_parallel, walk_threads, daytime=bool(daytime),
        weekend_night=bool(weekend_night), processes=any_parallel and in_processes)

    # 몫마다 따로 모은다 - 돌리는 쪽이 '다 끝났나' 를 제 몫의 결과 수로 본다.
    parts: List[List[AccountOutcome]] = [list(skipped)]
    unseen_waits = UNSEEN_WAITS if triggered_by in ("cron", TRIGGER_DAYTIME) else UNSEEN_WAITS[:1]
    status = STATUS_COMPLETED
    failure = ""        # 실행째 예외면 그 글 (`scan_runs.end_note`)
    early = False       # 시간이 남았는데 못 끝낸 계정을 두고 끝났나
    # 체크포인트 하나가 끝날 때마다 CPU 점유를 표본으로 모은다 (작은 파일
    # 두 개를 읽는 것이 전부라 재는 행위가 부하가 되지는 않는다). 갈래가 프로세스면 그들까지.
    load = loadstat.Accumulator(group=any_parallel and in_processes)
    active = _ActiveCounter()
    # 1분마다 터미널·로그에 부하 한 줄 (`loadwatch`), 5분마다 표본을 DB 로.
    total = len(accounts) + len(skipped)
    watch = loadwatch.Watch(
        settings, progress=lambda: (active(), len({outcome.account_id for part in parts for outcome in part}), total),
        mode="낮" if daytime else "밤", night=not daytime,
        note=guard.note if guard is not None else None,
    )
    saver = _LoadSaver(data_dir, run_id)

    def on_server_sample(sample) -> None:
        watch(sample)
        scan_now.BOARD.server_sample(sample, watch.verdict())
        saver.maybe()

    recorder = _on_the_side("부하 기록", lambda: _new_recorder(
        settings, load, active, on_server_sample,
        account_paths=[account.path for account in config_module.enabled_accounts(config)]))
    saver.recorder = recorder
    with scan_store.patient_session(data_dir) as conn:
        try:
            # 끝을 적지 못하고 끊긴 앞 실행 - 잠금은 우리가 쥐었으니 살아 있을 수 없다.
            try:
                scan_store.close_dead_runs(conn, run_id)
            except Exception:  # 앞 실행의 기록을 못 고쳐도 이 밤은 돈다
                sqlite_db.let_go(conn)
                logger.warning("끊긴 앞 실행의 기록을 닫지 못했습니다", exc_info=True)
            sqlite_db.retry_busy(conn, lambda: scan_store.start_run(conn, run_id, triggered_by))
            if only:
                sqlite_db.retry_busy(conn, lambda: scan_store.record_picked(conn, run_id, len(set(only))))
            sqlite_db.retry_busy(conn, lambda: scan_store.record_parallelism(
                conn, run_id, effective_parallel, weekend_night,
                mode=mode_of(bool(daytime), bool(weekend_night)), threads=walk_threads))
            # 요약 '지난밤' - 어느 계정을 어느 몫 · 갈래로 왜 그 차례에 (`scan_store.run_accounts`). 이 연결은 갈래들이
            # 도는 밤 내내 쉰다 - 못 썼으면 반드시 놓는다 (`sqlite_db.let_go`, 2026-12-26).
            try:
                plan_rows = _plan_rows(ranked, phases, lane_counts * len(phases) if after else lane_counts, skipped)
                sqlite_db.retry_busy(conn, lambda: scan_store.run_accounts.plan(conn, run_id, plan_rows),
                                     waits=JOURNAL_RETRY_WAITS)
            except Exception:  # 기록 실패가 스캔을 막지 않는다
                sqlite_db.let_go(conn)
                logger.warning("지난밤 기록(차례)을 남기지 못했습니다", exc_info=True)
            if chosen.rootless:
                _journal_note(conn, run_id, [account.account_id for account in chosen.rootless],
                              scan_store.run_accounts.note_text(scan_store.run_accounts.NOTE_NO_ROOTS))
            # 진행 보기가 '무슨 스캔이 몇으로 어디를' 읽는 판 - 우리 몫도 몇 초마다 잰다.
            _on_the_side("진행 보기", lambda: scan_now.BOARD.begin(
                data_dir, run_id, role=scan_now.ROLE_RUN, live=True, reading=detail_scan.reading,
                triggered_by=triggered_by,
                daytime=bool(daytime), weekend=bool(weekend_night), started_at=_utc_iso(local_now),
                mode=mode_of(bool(daytime), bool(weekend_night)),
                volumes=int(effective_parallel), allowed=int(effective_parallel),
                workers=max(1, int(settings.checkpoint_workers)), engine=str(settings.scan_engine),
                processes=bool(any_parallel and in_processes), accounts=int(total),
                skipped=len(skipped), guard=guard.board() if guard is not None else None,
                picked=[account.name for account in accounts if account.account_id in set(only)]))
            # 기준값은 반드시 **스캔을 시작하기 전에** 잡는다. 이 표본이 없으면
            # 나중에 "스캔 때문에 튄 것"과 "원래 그랬던 것"을 구분할 수 없다.
            if recorder is not None:
                _on_the_side("부하 기준값", lambda: recorder.baseline(warmup_seconds=baseline_warmup_seconds))
                _on_the_side("부하 기록", recorder.start)
            if guard_loop is not None:
                # 안전장치가 견줄 '쉴 때' 도 걸기 전에 (시험은 바탕 대기를 0 으로 부른다 - 그때는 기다리지 않는다)
                _on_the_side("안전장치 기준값", lambda: guard_loop.baseline(
                    seconds=loadguard.BASE_SECONDS if baseline_warmup_seconds > 0 else 0.0,
                    fallback=loadguard.fallback_reference(data_dir)))
                _on_the_side("부하 안전장치", guard_loop.start)

            deadline_reached = _deadline(settings, local_now, bypass_window, clock)

            # 잠금을 잃었으면(지워졌거나 다른 장비가 가져갔으면) 멈춘다 - 겹쳐 돌지 않게.
            stop_now = lambda: lock_lost() or scan_lock.is_stop_requested(data_dir, run_id)  # noqa: E731
            should_stop = stop_now

            for index, (phase, lanes) in enumerate(zip(turns, lane_counts)):
                if index:
                    # 앞 몫을 다 돌았다 (낮, 또는 갈래 하나인 밤) - 뒤 몫은 남은 시간에. 평일 밤도 주말도 같다 (2026-12-29
                    # 사용자 "평일 밤도 장비를 놀게 할 필요 없으니"). 앞 몫에서 못 끝낸 계정은 그 맨 앞에서 (`unfinished`).
                    if stop_now():
                        status = STATUS_STOPPED
                        break
                    if deadline_reached():
                        status = STATUS_PAUSED
                        break
                    again = unfinished(turns[index - 1], parts[-1])
                    if again:
                        logger.warning("못 끝낸 %d계정을 다음 몫 맨 앞에서 다시 잽니다: %s", len(again),
                                       ", ".join(account.name for account in again[:5]))
                        phase = again + phase
                        lanes = min(effective_parallel, plan_lanes(phase, parallel_accounts, per_volume))
                outcomes: List[AccountOutcome] = []
                parts.append(outcomes)
                status = _run_phase(
                    data_dir, phase, lanes, outcomes, settings=settings, run_id=run_id, clock=clock,
                    should_stop=should_stop, deadline_reached=deadline_reached,
                    deadline_at=_deadline_at(settings, local_now, bypass_window), in_processes=in_processes,
                    top_level_lister=top_level_lister, load=load, active=active, per_volume=per_volume,
                    throttle=throttle, urgent=chosen.urgent, unseen_waits=unseen_waits,
                    hand_over=index + 1 < len(turns), after=after)
                _reconcile_journal(conn, run_id, outcomes)
                # 한 계정에 결과 하나 - 다시 잰 것이 앞의 것을 대신한다
                fresh = {outcome.account_id for outcome in outcomes}
                for part in parts[:-1]:
                    part[:] = [outcome for outcome in part if outcome.account_id not in fresh]
            early = status == STATUS_PAUSED and not deadline_reached()
        except Exception as exc:  # 다음 실행이 체크포인트로 잇는다
            logger.exception("야간 상세 스캔 중 예외 발생")
            status = STATUS_ERROR
            failure = _note(scan_store.runs.END_ERROR, exc)
        finally:
            if guard_loop is not None:
                _on_the_side("부하 안전장치", guard_loop.stop)
            if guard is not None:
                _on_the_side("부하 안전장치", guard.close)
                if day_stats is not None:
                    day_stats.update(holds=guard.holds, held_seconds=guard.held_seconds,
                                     steps_down=guard.steps_down, lowest=guard.lowest_label(),
                                     top=loadguard.label(guard.top))
            # 기록기를 먼저 세운다. 스캔이 끝난 뒤의 표본은 "스캔 중"이 아니므로
            # 시계열에 섞이면 평균과 최고치를 함께 흐린다.
            if recorder is not None:
                _on_the_side("부하 기록", recorder.stop)
            _on_the_side("진행 보기", scan_now.BOARD.end)
            _close_journal(conn, run_id)
            _close_run(conn, run_id, status, load.summary(),
                       failure or _end_note(data_dir, run_id, status, not _within_window(settings, local_now),
                                            lock_lost, early))
            _save_run_load(conn, run_id, recorder, settings)
    return status, [outcome for part in parts for outcome in part], effective_parallel


def _close_run(conn, run_id: str, status: str, load, note: Optional[str]) -> None:
    """실행 줄을 마감한다 - 잠겨 있으면 기다렸다. 끝내 못 써도 예외를 내지 않는다.

    예전에는 여기서 DB 가 잠기면 밤새 다 돌고도 예외로 끝나, 요약 · 헬스체크 · 보고서가 하나도 안 남고 그 실행은 '도는
    중' 인 채였다 (2026-12-26). 못 닫은 줄은 다음 실행이 닫는다 (`close_dead_runs`)."""

    def write() -> None:
        scan_store.set_current_target(conn, run_id, None, None, None)
        scan_store.finish_run(conn, run_id, status, load=load, note=note)

    try:
        sqlite_db.retry_busy(conn, write)
    except Exception:
        logger.exception("실행 기록을 닫지 못했습니다 (다음 실행이 닫습니다) - 스캔 결과는 이미 저장됐습니다")


def picked_first(ranked, only: Sequence[str]) -> list:
    """고른 계정의 줄만 고른 차례로 - 뒤 몫으로 미루지 않는다 (`_fair_plan` 의 줄 꼴)."""

    rows = {row[0].account_id: row for row in ranked}
    return [(rows[account_id][0], False, scan_order.REASON_PICKED) for account_id in dict.fromkeys(only)
            if account_id in rows]


def _within_window(settings, moment: datetime) -> bool:
    return scan_window.is_within_window(moment, settings.detail_scan_window_start_hour,
                                        settings.detail_scan_window_end_hour, scan_window.weekend_through(settings))


def _end_note(data_dir: Path, run_id: str, status: str, by_day: bool, lock_lost: Callable[[], bool],
              early: bool = False) -> Optional[str]:
    """실행이 왜 끝났나 (`scan_runs.end_note`) - 다 돌았으면 None. 누가 멈췄는지는 중지 요청 파일이 안다. `by_day` 는
    밤 시간창 밖에서 시작했나 (`--full` 로 밤 세기를 준 낮 실행도), `early` 는 시간이 남았는데 못 끝낸 계정을 두고 끝났나."""

    runs, text = scan_store.runs, scan_store.run_accounts.note_text
    if status == STATUS_PAUSED and early:
        return runs.END_LEFT
    if status == STATUS_PAUSED:
        return runs.END_NIGHT_OPENS if by_day else runs.END_WINDOW
    if status != STATUS_STOPPED:
        return None
    asked = scan_lock.read_stop_request(data_dir)
    if asked is not None and asked.get("run_id") == run_id:
        who = "@".join(part for part in (str(asked.get("user") or ""), str(asked.get("host") or "")) if part)
        return text(runs.END_STOP, f"{asked.get('by') or '?'} {who}")
    return runs.END_LOCK_LOST if lock_lost() else runs.END_STOP


# 낮 실행이 쓰는 폴더 하나의 예산 (초). 순회 엔진은 안전장치를 걷던 자리에서 듣지만 (`loadguard`),
# `du` 엔진은 폴더 사이에서만 듣는다 - 폴더 하나가 15분(밤 예산)이면 그만큼 못 쉰다. 순회는 끊겨도
# 끝낸 아래 폴더를 남기므로 짧게 잘라도 잃는 것이 적다.
DAY_TASK_SECONDS = 300

# 낮 cron 실행 (`smvwp_cli.py scan --daytime`) 이 남기는 이름.
TRIGGER_DAYTIME = "daytime"


def day_settings(settings):
    """낮 방식 - 순회 스레드·폴더 예산을 낮 값으로."""

    import dataclasses

    return dataclasses.replace(
        settings,
        checkpoint_workers=max(1, int(getattr(settings, "daytime_walk_workers", 2))),
        detail_task_timeout_seconds=min(settings.detail_task_timeout_seconds, DAY_TASK_SECONDS),
    )


# 세기 묶음 - 스캔 세기 창의 세 줄 (평일 밤 · 주말 밤 · 낮).
MODE_NIGHT = "night"
MODE_WEEKEND = "weekend"
MODE_DAY = "day"


def mode_of(daytime: bool, weekend_night: bool) -> str:
    return MODE_DAY if daytime else (MODE_WEEKEND if weekend_night else MODE_NIGHT)


def planned_mode(settings, local_now: datetime, bypass_window: bool = True) -> str:
    """지금 실행하면 어느 세기로 도나 - 창의 '지금 실행' (`bypass_window`) 이 고르는 그대로.

    상세 스캔 머리가 세기 알약 셋 가운데 이것을 칠한다 (2026-12-08 "세팅하고 바로 실행")."""

    daytime = _is_daytime(settings, local_now, bypass_window)
    _count, weekend_night = resolve_parallel_accounts(local_now, settings)
    return mode_of(daytime, weekend_night and not daytime)


def _is_daytime(settings, local_now: datetime, bypass_window: bool) -> bool:
    """시간창 밖에서 손으로 연 실행 - 사람이 일하는 때다."""

    return bypass_window and not scan_window.is_within_window(
        local_now, settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour,
        scan_window.weekend_through(settings),
    )


def _utc_iso(local: datetime) -> str:
    """스캔 시계(현지 시각)를 실행 기록에 남기는 UTC ISO 로."""

    return local.astimezone(timezone.utc).isoformat()


def _skip_done_tonight(data_dir, accounts, local_now, settings):
    """이 밤에 이미 세대를 끝낸 계정을 뺀다. `(돌 계정, 건너뛴 결과)`.

    같은 밤에 두 번 재면 아침 보고서의 비교 기준이 '어제' 가 아니라 '몇 시간 전'
    이 된다 - 세대는 기본 둘만 남기므로 어제 세대가 밀려나, 증가 경로·새로 생긴
    과제·급증 알림이 통째로 비어 보인다. 밤중에 창을 새로 열거나(창의 자동 스캔),
    cron 과 창의 자동 스캔이 둘 다 켜져 있거나, 다른 장비에도 cron 이 있으면 같은
    밤에 야간 실행이 또 뜬다. 사람이 손으로 돌린 것(`bypass_window`)은 막지 않는다.
    """

    start = settings.detail_scan_window_start_hour
    end = settings.detail_scan_window_end_hour
    weekend = scan_window.weekend_through(settings)
    # 낮 실행(`DAYTIME`)도 같은 규칙 - 이번 하루에 이미 잰 계정은 밤이 다시 연다.
    tonight = scan_window.cycle_key(local_now, start, end, weekend)
    remaining, skipped = [], []

    def read():
        with scan_store.patient_session(data_dir) as conn:
            return scan_store.account_states(conn)

    states = sqlite_db.patiently(read, data_dir)
    for account in accounts:
        state = states.get(account.account_id) or scan_store.AccountScanState(account_id=account.account_id)
        finished = scan_window.local_time_of(state.last_completed_at) if state.last_completed_at else None
        if finished is not None and scan_window.cycle_key(finished, start, end, weekend) == tonight:
            skipped.append(AccountOutcome(
                account_id=account.account_id,
                account_name=account.name,
                baseline_status=BASELINE_SKIPPED,
                baseline_generation=state.last_completed_generation,
            ))
        else:
            remaining.append(account)
    return remaining, skipped


# 이 밤에 이미 세대를 끝낸 계정 (`_skip_done_tonight`).
BASELINE_SKIPPED = "skipped"


def _notify_growth(
    data_dir: Path,
    config: config_module.AppConfig,
    outcomes: List[AccountOutcome],
    now: datetime,
) -> int:
    """이번에 기준선을 완주한 계정에 대해 급증 경로 알림을 보낸다.

    직전 완료 세대와 **같은 경로끼리** 비교한 증가량만 본다 (순위 비교가 아님).
    비교할 이전 세대가 없는 첫 기준선에서는 알리지 않는다 - 전부 '신규'로
    잡혀 의미 없는 알림 폭탄이 되기 때문."""

    settings = config.settings
    if not settings.growth_alert_enabled:
        return 0

    accounts_by_id = {a.account_id: a for a in config.accounts}
    sent = 0
    state = None

    try:
        state = notifications.load_notify_state(data_dir)
        with scan_store.session(data_dir) as conn:
            for outcome in outcomes:
                if outcome.baseline_status != "done":
                    continue
                account = accounts_by_id.get(outcome.account_id)
                if account is None:
                    continue
                current = outcome.baseline_generation
                previous = current - 1
                if previous < 1:
                    continue  # 첫 기준선 - 비교 대상이 없다

                # 문턱은 화면과 같다 - 계정 크기의 일정 비율, 바닥값 있음
                # (`notable.growth_threshold_kb`). 예전에는 계정이 30TB 여도 폴더
                # 하나가 100GB(0.3%) 늘면 알렸고, 화면은 또 다른 값을 썼다.
                threshold_kb = notable.growth_threshold_kb(
                    scan_store.measured_total_kb(conn, account.account_id, current), settings
                )
                # 화면의 증가 경로 목록과 같은 깊이로 본다. 예전에는 기본값(깊이 1)
                # 이라 부모와 그 안의 자식이 같은 증가로 따로따로 알림을 냈다.
                rows = scan_store.growth_delta(
                    conn, account.account_id, current, previous, settings.detail_scan_top_n,
                    max_depth=settings.growth_list_max_depth,
                )
                for row in rows:
                    # 지난밤에 못 잰 곳은 얼마였는지 모른다 - 늘었다고 말할 수 없다.
                    if row["previous_note"] == scan_store.PREVIOUS_UNMEASURED:
                        continue
                    # previous_kb가 None이면 이전 세대에 없던 새 경로다. 새로 생긴
                    # 큰 디렉터리도 알릴 가치가 있으므로 현재 크기 전체를 증가분
                    # 으로 본다 (maybe_notify_growth가 그렇게 처리한다). 지난밤 나눠
                    # 잰 곳은 `growth_delta` 가 조각의 합을 지난 값으로 준다.
                    result = notifications.maybe_notify_growth(
                        data_dir,
                        account,
                        row["path"],
                        row["current_kb"],
                        row["previous_kb"],
                        state,
                        min_increase_kb=threshold_kb,
                        cooldown_minutes=settings.notification_cooldown_minutes,
                        now=now,
                        mode=settings.notification_mode,
                        command=settings.notification_command,
                        webhook_url=settings.notification_webhook_url,
                        timeout_seconds=settings.notification_timeout_seconds,
                    )
                    if result is not None:
                        sent += 1
    except Exception:  # pragma: no cover - 방어적 처리
        # 연결을 못 열어도 여기서 멈춘다 - 스캔 결과는 이미 저장됐고, 알림을
        # 못 보낸 것이 스캔을 실패로 만들지는 않는다.
        logger.exception("급증 알림 발송 실패 (스캔 결과는 이미 저장됨)")

    try:
        if state is not None:
            notifications.save_notify_state(data_dir, state)
    except Exception:  # 이 뒤에 요약 · 헬스체크 · 보고서가 남아 있다
        logger.exception("급증 알림 상태를 남기지 못했습니다 (같은 알림이 한 번 더 갈 수 있습니다)")
    return sent


def _prune_orphan_search_indexes(data_dir: Path, config: config_module.AppConfig) -> None:
    """설정에서 사라졌거나 이름 목록을 끈 계정의 목록을 지운다 (`names/` 안, 이 도구가 만든 것).

    검색 창에서 끌 때도 지우지만, 그때 창이 먼저 닫히는 등으로 남을 수 있다. 야간 실행마다
    한 번 더 대조해 남은 것이 쌓이지 않게 한다."""

    try:
        active = [account.account_id for account in config.accounts if account.search_indexing]
        removed = search_index.prune(data_dir, active)
        if removed:
            logger.info("이름 목록 %d개를 지웠습니다 (뺀 계정 · 끈 계정)", removed)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("이름 목록 정리 실패")


def drop_snapshot_records(data_dir: Path, config: config_module.AppConfig) -> Dict[str, dict]:
    """계정 바로 아래 스냅샷 폴더(`.snapshot*` 등)의 옛 기록을 걷어낸다 - `{계정 이름: 결과}`.

    예전 규칙은 이름이 꼭 `.snapshot` 인 것만 뺐다 (`smvwp.snapshots`). 걷어낸 계정은 남겨 둔
    요약도, 남겨 둔 헬스체크 대조도 지운다 (대조는 백업 쪽 계정의 줄도 읽고, 그 열쇠는 세대라
    줄을 지워도 그대로다) - 부르는 쪽이 곧 다시 남긴다 (`save_summaries`, `health.save_results`).
    걷어낼 것이 없으면 아무것도 쓰지 않는다."""

    done: Dict[str, dict] = {}
    with scan_store.session(data_dir) as conn:
        for account in config.accounts:
            result = scan_store.drop_snapshot_rows(conn, account.account_id, account.path)
            if not result["rows"]:
                continue
            conn.execute("DELETE FROM scan_summaries WHERE account_id = ?", (account.account_id,))
            done[account.name] = result
            logger.warning(
                "%s: 계정 바로 아래 스냅샷 폴더(%s)의 기록 %d줄을 걷어냈습니다 - 사본이라 재면 같은 "
                "데이터를 여러 번 셉니다. 이제 재지 않습니다",
                account.name, ", ".join(result["dirs"]), result["rows"],
            )
        if done:
            conn.execute("DELETE FROM health_results")
            conn.commit()
    return done


def _drop_snapshot_records(data_dir: Path, config: config_module.AppConfig) -> None:
    """스캔을 시작할 때 - 걷어냈으면 요약과 헬스체크 대조를 바로 다시 남긴다 (창이 스스로
    세지 않게). 한 번뿐인 일이다 - 다음부터는 걷어낼 것이 없다."""

    try:
        if not drop_snapshot_records(data_dir, config):
            return
        save_summaries(data_dir, config)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("스냅샷 폴더의 옛 기록을 걷어내지 못했습니다 (다음 바퀴가 고칩니다)")
        return
    _save_health(data_dir, config)


def _save_summaries(data_dir: Path, config: config_module.AppConfig) -> None:
    """야간 스캔이 끝날 때 - 실패해도 창이 스스로 읽으므로 기록만 한다."""

    try:
        save_summaries(data_dir, config)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("스캔 탭 요약을 남기지 못했습니다 (창이 스스로 읽습니다)")


def _advance_pass(data_dir: Path, config: config_module.AppConfig) -> None:
    """야간 스캔이 끝날 때 - 실패해도 화면이 어림하므로 기록만 한다."""

    try:
        advance_pass(data_dir, config)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("한 바퀴의 시작을 남기지 못했습니다 (화면이 어림합니다)")


def advance_pass(data_dir: Path, config: config_module.AppConfig, now: Optional[datetime] = None) -> Optional[str]:
    """'모든 계정 한 바퀴' 의 시작을 남긴다 (`scan_overview` 참고). 남긴 값을 준다.

    볼 수 있는 계정이 모두 이번 바퀴에 끝났으면 지금이 다음 바퀴의 시작이다. 그 바퀴의 시작도 함께 남긴다
    (`PASS_PREVIOUS_KEY`) - 다 돈 바퀴는 다음 시간창이 열릴 때까지 100% 로 보여야 한다. 아직
    남긴 적이 없으면 화면이 어림하던 값(가장 오래전 완료)을 남기고, 모두 한 밤에 끝냈으면 그것이 한 바퀴다. 경로를 못 본
    계정은 기다리지 않는다 - 경로가 돌아오기 전에는 잴 수 없다. 담기는 위치가 없어 재지 않는
    백업 계정도 (`scan_roots`)."""

    def moment(stamp):
        return scan_window.local_time_of(stamp) if stamp else None

    with scan_store.session(data_dir) as conn:
        stored = scan_store.get_meta(conn, PASS_STARTED_KEY)
        states = scan_store.account_states(conn)
        visible = [
            states.get(account.account_id) or scan_store.AccountScanState(account_id=account.account_id)
            for account in config_module.enabled_accounts(config) if scan_roots(account) != []
        ]
        visible = [state for state in visible if not state.unavailable_reason]
        finished = [moment(state.last_completed_at) for state in visible]
        start = stored
        if start is None:
            known = [stamp for stamp in finished if stamp is not None]
            if not known:
                return None
            oldest = min(known)
            start = next(
                state.last_completed_at for state in visible
                if moment(state.last_completed_at) == oldest
            )
        begun = moment(start)
        whole = bool(visible) and None not in finished
        if whole and (all(stamp > begun for stamp in finished)
                      or stored is None and len({scan_window.cycle_of(stamp, config.settings) for stamp in finished}) == 1):
            start = _utc_iso(now or datetime.now())
            if stored is not None:
                scan_store.set_meta(conn, PASS_PREVIOUS_KEY, stored)
        if start != stored:
            scan_store.set_meta(conn, PASS_STARTED_KEY, start)
    return start


def _save_health(data_dir: Path, config: config_module.AppConfig) -> None:
    """헬스체크 대조 결과를 남긴다 - 창이 열 때마다 대조하지 않게 (`health.check_all`).

    대조는 프로젝트·백업 계정의 디렉터리 전체를 읽는다. 사람이 기다리는 창보다
    밤의 스캔이 하는 편이 낫다. 실패해도 창이 스스로 대조하므로 기록만 한다."""

    from . import health

    try:
        health.save_results(data_dir, config)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("헬스체크 결과를 남기지 못했습니다 (창이 스스로 대조합니다)")


def _generate_reports(data_dir: Path, config: config_module.AppConfig, now: datetime) -> None:
    """스캔이 끝나면 보고서를 갱신한다.

    보고서 생성 실패가 스캔 결과 자체를 무효로 만들면 안 된다 - 스캔 데이터는
    이미 DB에 안전하게 들어갔으므로, 여기서 나는 오류는 기록만 하고 넘어간다."""

    kinds = [reports.DAILY, reports.CLEANUP]
    if reports.should_build_weekly(config, now):
        kinds.append(reports.WEEKLY)
    try:
        reports.generate(data_dir, config, kinds=kinds, now=now)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("보고서 생성 실패 (스캔 결과는 이미 저장됨)")


def stop_own_run(data_dir: Path, by: str = scan_store.runs.STOP_CLOSED) -> Optional[str]:
    """**이 프로세스가** 잠금을 쥔 실행에만 중지를 요청하고 그 run_id 를 준다.

    창을 닫을 때 쓴다. 남의 실행(cron, 다른 창, 다른 장비)이 쥐고 있거나 아무도
    쥐고 있지 않으면 None - 건드리지 않는다."""

    info = scan_lock.read_lock(data_dir)
    if info is None or not scan_lock.is_mine(info):
        return None
    scan_lock.request_stop(data_dir, info.run_id, by=by)
    return info.run_id


def mark_interrupted_run(data_dir: Path, run_id: str) -> bool:
    """그 실행이 아직 `running` 이면 `stopped`로 마감하고 잠금을 푼다.

    창을 닫아 스캔 스레드가 잘리면 `run_nightly_scan`의 `finally`가 돌지 못해
    실행 행이 영영 `running`으로 남는다. 다음에 GUI를 열었을 때 "최근 실행:
    running"이 계속 보이면 지금 뭔가 돌고 있는 것으로 오해하게 된다.

    잠금도 함께 푼다. `is_locked`가 pid 생존을 확인하므로 남아 있어도 다음
    스캔을 막지는 않지만, 실제 상태와 파일을 굳이 어긋나게 둘 이유가 없다.
    """

    with scan_store.session(data_dir) as conn:
        row = scan_store.run_by_id(conn, run_id)
        if row is None or row["status"] != "running":
            return False
        scan_store.run_accounts.interrupt_running(conn, run_id)
        scan_store.finish_run(conn, run_id, STATUS_STOPPED,
                              note=_end_note(data_dir, run_id, STATUS_STOPPED, False, lambda: False))

    scan_lock.release_lock(data_dir, run_id)
    return True


def request_stop(data_dir: Path, by: str = "") -> bool:
    """현재 실행 중인 야간 스캔에 안전 중지를 요청한다 (`by` 는 어디서 - `scan_store.runs.STOP_*`). 실행 중인 게
    없으면 False."""

    info = scan_lock.read_lock(data_dir)
    if info is None:
        return False
    scan_lock.request_stop(data_dir, info.run_id, by=by)
    return True
