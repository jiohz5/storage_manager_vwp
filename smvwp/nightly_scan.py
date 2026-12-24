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
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Collection, Dict, List, Optional, Sequence

from . import (
    config as config_module,
    detail_scan,
    dir_memo,
    feedback,
    health,
    loadguard,
    loadtest,
    loadtest_mark,
    loadwatch,
    lane_queue,
    lock_log,
    night_view,
    notable,
    notifications,
    paths,
    reports,
    loadstat,
    servermon,
    scan_lock,
    scan_now,
    scan_order,
    scan_store,
    scan_window,
    search_index,
    verify_files,
    sqlite_db,
    store,
    tiers,
)

# 읽기 모델(스캔 상태·요약)은 `scan_status` 로 옮겼다. 예전 이름으로 부르는 곳(창·CLI·
# 시험)이 그대로 돌게 여기서 다시 내보낸다. **바꿔치기(patch)는 `smvwp.scan_status` 의
# 이름에 해야** 그 모듈 안의 호출이 따라온다.
from .scan_status import (
    OWNERS_SHOWN,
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
)

__reexported__ = (
    OWNERS_SHOWN, PASS_STARTED_KEY, SUMMARY_FORMAT, AccountScanSnapshot,
    StatusSnapshot, _settled_parts, _stored_summary, _summary_key, get_status_snapshot,
    outdated_summaries, save_summaries,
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

    def claim(self, conn, account_id: str, kind: str, generation: int):
        """다음 체크포인트를 잡는다. 남은 것이 없으면 None. 미뤄 둔 것은 다른 것이 다 나간 뒤에."""

        with self._lock:
            row = scan_store.next_pending(
                conn, account_id, kind, generation,
                exclude_ids=self._claimed | self._later | self._given_up
            )
            if row is None and self._later:
                row = scan_store.next_pending(
                    conn, account_id, kind, generation, exclude_ids=self._claimed | self._given_up
                )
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

    def given_up(self) -> int:
        with self._lock:
            return len(self._given_up)

    def release(self, checkpoint_id) -> None:
        with self._lock:
            self._claimed.discard(checkpoint_id)

    def busy(self) -> int:
        with self._lock:
            return len(self._claimed)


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

    끝까지 비웠으면 `DRAIN_DONE`, 중지·시간창으로 멈췄으면 `DRAIN_INTERRUPTED`,
    체크포인트 처리가 예상 못한 오류로 끝났으면 `DRAIN_FAILED`.

    `handle(conn, checkpoint)`가 체크포인트 하나를 처리한다 (크기 측정).
    """

    dispatcher = _CheckpointDispatcher()
    interrupted = threading.Event()
    failed = threading.Event()

    def worker():
        with scan_store.patient_session(data_dir) as conn:
            while True:
                if should_stop() or deadline_reached():
                    interrupted.set()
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
                try:
                    handle(conn, checkpoint)
                except Exception as exc:
                    if sqlite_db.is_busy(exc) and dispatcher.put_back(checkpoint["id"]):
                        # 잰 것을 넣다 스캔 DB 가 (넣기의 다시 하기 `detail_scan.SAVE_RETRY_WAITS` 를 다
                        # 써도) 잠겨 있었다. 그 하나 때문에 계정의 밤을 멈추지 않는다 - 대기로 두고 다른
                        # 것을 다 한 뒤 다시 (2026-12-21 실기 `E-DXHK6-NWBJ2-OE`, 프로젝트 계정들이
                        # '오류' 로 그 밤을 잃음).
                        logger.warning("스캔 DB 가 잠겨 넣지 못했습니다 - 대기로 두고 맨 뒤에 다시: %s",
                                       checkpoint["path"])
                        lock_log.write(data_dir, lock_log.LATER, account=account.name, path=checkpoint["path"])
                        continue
                    # 예상 못한 오류(예: NFS 위의 "database is locked"). 예전에는
                    # 작업자가 여럿이면 이 예외가 스레드만 조용히 끝냈고, 다 죽으면
                    # 아무도 중단을 알리지 않아 체크포인트가 대기 중인데도 세대가
                    # '완료' 로 기록됐다. 그 체크포인트는 대기로 남아 다음 실행이
                    # 이어받는다. 까닭은 밤 기록에 (`run_accounts.NOTE_CHECKPOINT` - 화면의 '오류' 옆).
                    logger.exception("체크포인트 처리 실패: %s", checkpoint["path"])
                    detail_scan.clock_add(account.account_id, note=_note(
                        scan_store.run_accounts.NOTE_CHECKPOINT, exc, checkpoint["path"]))
                    failed.set()
                    if sqlite_db.is_busy(exc):
                        # 다시 해도 잠겼던 것은 이 실행에서 놓는다 (대기로 남아 다음 실행이 잇는다) -
                        # 다른 작업자는 남은 것을 계속 한다.
                        lock_log.write(data_dir, lock_log.SKIP, account=account.name, path=checkpoint["path"])
                        continue
                    return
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

    if failed.is_set():
        return DRAIN_FAILED
    return DRAIN_INTERRUPTED if interrupted.is_set() else DRAIN_DONE


# 잠겨 못 넣은 체크포인트를 맨 뒤로 미루는 번 (하나마다) - 넘으면 이 실행에서는 놓는다 (`_CheckpointDispatcher`).
BUSY_PUT_BACKS = 2
# 이만큼 놓았으면 잠김이 가시지 않는 것 - 그 계정의 작업자를 거둔다.
BUSY_GIVE_UPS = 3


# 두 몫을 차례로 돌 때 남기는 줄 - `diagnose` 가 진단 코드 O 칸으로 모은다 (`field_check._shift_order`).
SHIFT_LOG = "%s 몫 %d개 먼저, 그다음 %s %d개 (남은 시간이 있으면)"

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
    """'지금 이 경로' (표시 전용) - 잠겨 못 적어도 스캔은 간다."""

    try:
        scan_store.set_current_target(conn, run_id, account_id, kind, path)
    except Exception as exc:
        if conn.in_transaction:
            conn.rollback()
        if not sqlite_db.is_busy(exc):
            raise
        logger.info("지금 경로를 적지 못했습니다 (스캔 DB 잠김 - 표시만 늦습니다): %s", path)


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

    `later(계정)` 이 참인 계정은 이 시간대의 몫이 아니다 - 몫인 계정이 다 끝난 뒤로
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
    with scan_store.session(data_dir) as conn:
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


def night_projects_only(daytime: bool, settings, holiday: bool = False) -> bool:
    """평일 밤은 프로젝트만 - 뒤 몫(백업)을 아예 열지 않나 (`strict_shift` 이고 주말 · 공휴일 구간이 아닐 때).

    2026-12-18 사용자 "백업 계정 스캐닝은 평일 주간에 새로 생긴 dir 기준으로만" · "평일 밤이건 주말이건
    프로젝트 계정들 위주로", 2026-12-20 "금 22시부터 월 06시를 한 구간으로 잡고 프로젝트 계정이 스캐닝이
    끝나면 백업 계정을 확인". 주말 · 공휴일 구간(`holiday`)은 프로젝트가 모두 바퀴를 끝낸 뒤에 백업을 연다
    (`projects_unfinished`). 낮 스캔이 꺼져 있으면 백업이 돌 때가 밤뿐이라 평일 밤에도 프로젝트 뒤에 연다."""

    return strict_shift(daytime, settings) and not holiday


def projects_unfinished(outcomes) -> List[str]:
    """앞 몫에서 바퀴를 못 끝낸 계정 이름 - 경로를 못 본 계정 · 이 구간에 이미 끝낸 계정은 빼고.

    오류로 끝난 프로젝트는 '끝났다' 가 아니다 (판 .18.1 - 예전에는 오류로 끝나도 몫이 끝난 것으로 보여 백업이
    돌았다). 경로를 못 본 계정은 돌아도 끝낼 수 없으니 백업을 막지 않는다."""

    return [outcome.account_name for outcome in outcomes
            if outcome.baseline_status not in (DRAIN_DONE, BASELINE_UNAVAILABLE, BASELINE_SKIPPED)]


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
    if roots:
        # 백업 계정 - 계정 설정의 '담기는 위치' 아래만 (`scan_roots`). 없는 위치는 빼고 알린다.
        top_dirs = [root for root in roots if os.path.isdir(root)]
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
    else:
        top_dirs = top_level_lister(account.path)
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
        conn.rollback()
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
    except Exception:  # pragma: no cover - 방어적 처리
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
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("바뀐 곳을 남기지 못했습니다: %s", account.name)
    if not same_scope:
        try:
            scan_store.set_meta(conn, scope_key, scope)
        except Exception:  # pragma: no cover - 방어적 처리
            logger.exception("잰 범위를 남기지 못했습니다: %s", account.name)
    scan_store.prune_old_generations(conn, account.account_id, settings.detail_scan_keep_generations)


def _unavailable_reason(conn, account, state, top_dirs) -> "Optional[tuple[str, str]]":
    """계정 경로를 이 밤에 볼 수 없으면 `(까닭, 세부)`. 볼 수 있으면 None.

    까닭은 문장이 아니라 코드다 (`UNAVAILABLE_*`) - 화면이 자기 언어로 말한다.

    여기서 빈 세대를 '완료' 로 남기면 다음 밤의 비교 기준이 빈 세대가 된다 - 경로가
    돌아오는 순간 모든 디렉터리가 '새로 생김' 이 되고, 큰 것마다 급증 알림이
    나간다. 마운트가 빠지거나, 경로가 지워지거나 이름이 바뀌거나, 권한이 바뀐
    밤이 그렇다."""

    if top_dirs:
        return None
    try:
        with os.scandir(account.path):
            pass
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
    since = _journal_start(conn, run_id, account, lane)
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
                # 스캔 DB 잠김은 지나간다 - 끝낸 폴더는 남아 있으니 쉬었다 그 자리부터 잇는다.
                if not waits or not sqlite_db.is_busy(exc) or deadline_reached():
                    raise
                conn.rollback()
                wait = waits.pop(0)
                logger.warning("%s: 스캔 DB 가 잠겨 %.0f초 뒤 이어서 잽니다 (%s)", account.name, wait,
                               feedback.exception_code(exc))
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


def _journal_write(account, what: str, write) -> None:
    waits = list(JOURNAL_RETRY_WAITS)
    while True:
        try:
            write()
            return
        except Exception as exc:  # 기록 실패가 스캔을 막지 않는다
            if waits and sqlite_db.is_busy(exc):
                time.sleep(waits.pop(0))
                continue
            logger.warning("%s: 지난밤 기록(%s)을 남기지 못했습니다", account.name, what, exc_info=True)
            return


def _journal_start(conn, run_id: Optional[str], account, lane: Optional[int] = None) -> Optional[str]:
    """요약 '지난밤' 의 줄 - 계정을 시작했다, 어느 갈래에서 (`scan_store.run_accounts`). 못 써도 스캔은 돈다.
    시간을 어디에 쓰나도 여기서부터 잰다 (`detail_scan.begin_clock`)."""

    detail_scan.begin_clock(account.account_id)
    if not run_id:
        return None
    try:
        return scan_store.run_accounts.started(conn, run_id, account.account_id, lane=lane)
    except Exception:  # 기록 실패가 스캔을 막지 않는다
        logger.warning("%s: 지난밤 기록(시작)을 남기지 못했습니다", account.name, exc_info=True)
        return None


def _journal_end(conn, run_id: Optional[str], account, status: str, generation, since: Optional[str],
                 note: Optional[str] = None) -> Optional[str]:
    """끝난 까닭을 돌려준다 (없으면 None)."""

    clock = detail_scan.take_clock(account.account_id)
    note = note or (clock.note if clock is not None and clock.note else None)
    if not run_id:
        return note
    _journal_write(account, "끝", lambda: scan_store.run_accounts.ended(
        conn, run_id, account.account_id, status, generation, since, note=note, clock=clock))
    return note


def _journal_index(conn, run_id: Optional[str], account, seconds: float) -> None:
    if run_id:
        _journal_write(account, "이름 목록", lambda: scan_store.run_accounts.index_done(
            conn, run_id, account.account_id, seconds))


def _process_account_safely(conn, data_dir, account, *args) -> "AccountOutcome":
    """`_process_account` - 그 계정에서 예외가 나도 갈래의 다음 계정은 돈다.

    예전에는 예외가 갈래 밖으로 나가 그 갈래에 줄 선 계정이 모두 그 밤 '차례 전에 끝남'
    이 됐다 (2026-12-18 사용자 "상세 스캔 결과에 오류도 있었음 · 차례 전에 끝난 이유는"). 까닭은
    밤 기록에 이미 남았다 (`_process_account`)."""

    try:
        return _process_account(conn, data_dir, account, *args)
    except Exception as exc:
        logger.exception("계정 %s 를 재다 오류 - 갈래는 다음 계정으로 갑니다", account.name)
        if conn.in_transaction:
            conn.rollback()      # 다음 계정이 같은 연결을 쓴다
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
    conn,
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
    """지금까지의 동작 그대로 - 계정을 하나씩 순서대로."""

    def run_one(account):
        active.enter()
        try:
            return _process_account_safely(
                conn, data_dir, account, settings, clock, should_stop, deadline_reached,
                top_level_lister, load, run_id)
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


def raw_stop(should_stop):
    """'멈출까?' 에서 차례 기다림(게이트)을 뺀 것 - 걷는 중에 물어도 막히지 않는다.

    순회 스레드가 게이트를 부르면 과부하로 차례를 기다리는 동안 걷던 폴더가 멈춰 선다."""

    return getattr(should_stop, "raw_stop", should_stop)


def _gated(gate, should_stop):
    """폴더로 가기 전 '멈출까?' 를 묻기 전에 차례부터 (`loadwatch.VolumeGate`). 없으면 그대로.

    걷는 중에 물을 '지금 몇 스레드?' (`hold` - 차례를 잃었으면 0) 도 달아 준다 (`_process_baseline`)."""

    if gate is None:
        return should_stop

    def ask() -> bool:
        gate.wait()
        return should_stop()

    ask.raw_stop = raw_stop(should_stop)
    ask.hold = gate.permit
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
) -> str:
    """갈래들이 줄에서 계정을 집어 다 돌 때까지. 갈래를 띄우는 법(`launch(갈래, 차례, 계정)`)과 거두는 법
    (`settled(갈래, 계정, 예외 또는 None)`)만 스레드와 프로세스가 다르다.

    - 안전장치가 갈래를 줄여 놓은 동안에는 새 계정을 시작하지 않는다 - 시작만 하고 선 계정이 늘지 않게.
    - 스캔 DB 가 잠겨 못 끝낸 계정은 `LOCK_ROUND_WAITS` 쉬고 이 실행 안에서 다시 (`_again_after_lock` 과 같은
      약속). 그동안 갈래는 다른 계정을 돈다.
    - 갈래가 죽으면(메모리 · 세그폴트 · kill) 그 계정을 맨 뒤에 한 번 더 세운다. 두 번 죽이면 놓는다.
    - 멈춤 요청 · 시간창이 끝나면 새로 걸지 않고, 도는 갈래가 폴더 사이에서 스스로 물러나기를 기다린다."""

    queue = lane_queue.LaneQueue(accounts, volumes_of(accounts), per_volume, urgent)
    idle = list(range(max(1, int(lanes))))
    pending: Dict[concurrent.futures.Future, tuple] = {}
    later: List[tuple] = []                      # (다시 잴 때, 계정) - 스캔 DB 가 잠겨 못 끝냄
    rounds: Dict[str, int] = {}                  # 잠겨 다시 재기로 한 수
    locked: Dict[str, AccountOutcome] = {}       # 아직 다시 재지 못한 계정의 마지막 결과
    died: set = set()
    interrupted = False

    def closing() -> bool:
        return should_stop() or past_deadline()

    def room() -> bool:
        return throttle is None or len(pending) < int(throttle.allowed.value)

    def start_ready() -> None:
        now = time.monotonic()
        for item in [item for item in later if item[0] <= now]:
            later.remove(item)
            account = item[1]
            number = rounds[account.account_id]
            lock_log.write(data_dir, lock_log.AGAIN, account=account.name,
                           seconds=LOCK_ROUND_WAITS[number - 1], round=number)
            queue.put_back(account)
        while idle and room():
            account = queue.take()
            if account is None:
                return
            lane = idle.pop(0)
            try:
                future = launch(lane, queue.turn(account), account)
            except Exception as exc:  # 프로세스를 못 띄웠다 (메모리 · 프로세스 수)
                future = concurrent.futures.Future()
                future.set_exception(exc)
            pending[future] = (lane, account)

    def finished(lane: int, account, future) -> None:
        nonlocal interrupted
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
            if account.account_id not in died and not closing():
                died.add(account.account_id)
                logger.warning("%s 는 다른 계정을 다 건 뒤 새 갈래로 한 번 더 잽니다", account.name)
                queue.put_back(account, last=True)
            return
        if settled is not None:
            settled(lane, account, None)
        if outcome is None:       # 시작하기 전에 시간창이 끝났거나 멈춤 요청
            return
        number = rounds.get(account.account_id, 0)
        if outcome.busy and number < len(LOCK_ROUND_WAITS):
            wait = LOCK_ROUND_WAITS[number]
            rounds[account.account_id] = number + 1
            locked[account.account_id] = outcome
            later.append((time.monotonic() + wait, account))
            logger.warning("스캔 DB 가 잠겨 못 끝낸 %s 를 %.0f초 뒤 다시 잽니다 (%d/%d)", account.name, wait,
                           number + 1, len(LOCK_ROUND_WAITS))
            return
        locked.pop(account.account_id, None)
        outcomes.append(outcome)
        interrupted = interrupted or _outcome_interrupted(outcome)
        if outcome.busy:
            lock_log.write(data_dir, lock_log.LEFT, account=account.name, account_id=account.account_id)
        elif number and outcome.baseline_status == DRAIN_DONE:
            lock_log.write(data_dir, lock_log.RECOVERED, account=account.name, account_id=account.account_id)

    while True:
        ending = closing()
        if not ending:
            start_ready()
        more = not ending and (len(queue) or later)
        if not pending:
            if not more:
                break
            _sleep(LANE_POLL_SECONDS if len(queue) else min(
                LANE_POLL_SECONDS, max(0.0, min(when for when, _account in later) - time.monotonic())))
            continue
        # 걸 것이 남았으면 자주 본다 - 안전장치가 갈래를 되돌렸거나 다시 잴 때가 됐거나
        ready, _waiting = concurrent.futures.wait(
            list(pending), timeout=LANE_POLL_SECONDS if more else None,
            return_when=concurrent.futures.FIRST_COMPLETED)
        for future in [future for future in pending if future in ready]:     # 건 차례대로
            lane, account = pending.pop(future)
            finished(lane, account, future)

    for account_id, outcome in locked.items():   # 다시 잴 때가 오기 전에 시간창이 끝났다 - 다음 실행이 잇는다
        outcomes.append(outcome)
        lock_log.write(data_dir, lock_log.LEFT, account=outcome.account_name, account_id=account_id)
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

    with concurrent.futures.ThreadPoolExecutor(max_workers=lanes, thread_name_prefix="smvwp-lane") as pool:
        return _run_lanes(data_dir, accounts, lanes, per_volume,
                          lambda lane, turn, account: pool.submit(work, lane, turn, account),
                          should_stop, deadline_reached, outcomes, throttle, urgent=urgent)


# 자식 프로세스가 받은 세기 (`_child_init`) - 없으면 차례 없이 돈다.
_CHILD_THROTTLE: Optional[tuple] = None


def _child_init(allowed, turns, threads=None) -> None:
    global _CHILD_THROTTLE
    _CHILD_THROTTLE = (allowed, turns, threads)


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
            handler = logging.FileHandler(path, encoding="utf-8")
        except OSError:
            continue
        handler.setFormatter(form)
        root.addHandler(handler)


def _run_lane_job(job: _LaneJob) -> Optional[AccountOutcome]:
    """자식 프로세스에서 - 계정 하나. 시작하기 전에 멈출 때가 됐으면 None."""

    _child_logging(job)
    data_dir = Path(job.data_dir)
    checked = {"at": None, "lost": False}

    def lost() -> bool:
        # 부모가 죽었으면 (cron 프로세스가 강제 종료) 멈춘다 - 잠금 없이 돌지 않게.
        if os.getppid() != job.parent_pid:
            return True
        now = time.monotonic()
        if checked["at"] is None or now - checked["at"] >= CHILD_LOCK_CHECK_SECONDS:
            checked["at"] = now
            held = scan_lock.read_lock(data_dir)
            checked["lost"] = held is None or held.run_id != job.run_id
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
        scan_now.BOARD.begin(data_dir, job.run_id, role=scan_now.ROLE_GROUP, group=job.account.name)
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
            scan_now.BOARD.end()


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

    def retire(lane: int, wait: bool) -> list:
        pool, processes = running.pop(lane, (None, []))
        if pool is not None:
            pool.shutdown(wait=wait, cancel_futures=not wait)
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
        processes = retire(lane, wait=exc is None)
        if exc is not None:
            _lane_died(data_dir, run_id, account, exc, processes)

    logger.info("계정 %d개를 %d갈래(프로세스)로 돌립니다 - 한 볼륨에 %d개까지", len(accounts), lanes, per_volume)
    try:
        return _run_lanes(data_dir, accounts, lanes, per_volume, launch, should_stop,
                          lambda: deadline_at is not None and datetime.now() >= deadline_at,
                          outcomes, throttle, settled, urgent)
    finally:
        for lane in list(running):
            retire(lane, wait=False)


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
        with scan_store.session(data_dir) as conn:
            run_accounts.set_note(conn, run_id, [account.account_id],
                                  run_accounts.note_text(run_accounts.NOTE_LANE_DIED, detail),
                                  only_status=run_accounts.RUNNING, ended_at=scan_store.utc_now_iso())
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
    keeper.start()
    # 창이 DB 대신 읽는 상세 스캔 상태 파일을 도는 동안 몇십 초마다 (`scan_view`).
    viewer = _ViewKeeper(data_dir, own_config)
    viewer.start()
    try:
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
        scan_lock.release_lock(data_dir, run_id)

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
    finished_at = clock()
    _notify_growth(data_dir, config, outcomes, finished_at)
    _prune_orphan_search_indexes(data_dir, config)
    _save_summaries(data_dir, config)
    _advance_pass(data_dir, config)
    _write_scan_view(data_dir, own_config)
    night_view.write_quietly(data_dir)
    _save_health(data_dir, config)
    _generate_reports(data_dir, config, finished_at)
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
        _save_samples(conn, run_id, recorder)
        scan_store.prune_load_samples(conn, settings.load_sample_retention_days)
        # 스캔 중 표본은 촘촘해서 금방 쌓인다 - 상시 표본보다 짧게 둔다.
        scan_store.prune_server_samples(
            conn,
            settings.load_sample_retention_days,
            source=scan_store.SOURCE_SCAN,
        )
    except Exception:  # pragma: no cover - 측정 기록 실패가 스캔을 실패로 만들지 않는다
        logger.exception("리소스 표본 저장 실패")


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
    scan_lock.clear_stop_request(data_dir)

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
    # 낮은 백업 위주, 밤은 프로젝트 위주 (2026-12-13) - 몫이 아닌 계정은 몫이 다 끝난 뒤에
    # 따로 돈다 (`scan_order` 의 '낮은 백업 위주').
    urgent: set = set()
    ranked = _fair_plan(
        data_dir, config_module.enabled_accounts(config), settings, local_now,
        later=off_shift(daytime), strict=strict_shift(daytime, settings), urgent=urgent,
    )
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
    elif not bypass_window or skip_done:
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
    phases = shift_phases(accounts, deferred_ids)
    # 주말 · 공휴일 한 구간 (금 22시 ~ 월 아침, `scan_window.weekend_block`) - 백업은 프로젝트가 모두 끝난 뒤에.
    holiday = bool(weekend_night) or scan_window.weekend_block(
        local_now, settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour,
        scan_window.weekend_through(settings)) is not None
    per_volume = night_per_volume(settings, bool(daytime), bool(weekend_night))
    lane_counts = [plan_lanes(phase, parallel_accounts, per_volume) for phase in phases]
    # 기록 · 세기는 두 몫 가운데 많이 동시에 도는 쪽으로 (몫마다 갈래 수가 다를 수 있다).
    effective_parallel = max(lane_counts or [1])
    any_parallel = effective_parallel > 1
    if len(phases) > 1:
        logger.info(SHIFT_LOG, "백업" if daytime else "프로젝트", len(phases[0]),
                    "프로젝트" if daytime else "백업", len(phases[1]))

    # 부하 안전장치 (2026-12-16) - 10초마다 부하 시험과 같은 기준으로 재고, 걸리면 바로 멈춰 1분 지켜본 뒤
    # 한 단계 낮춰 다시 건다 (`loadguard`). 낮은 늘, 밤 · 주말은 설정 `night_load_guard` 로.
    throttle: Optional[_Throttle] = None
    guard: Optional[loadguard.LoadGuard] = None
    guard_loop: Optional[loadguard.GuardLoop] = None
    _engine, _checkpoints, walk_threads = _engine_plan(settings)
    if daytime or getattr(settings, "night_load_guard", True):
        throttle = _Throttle(effective_parallel, processes=any_parallel and in_processes,
                             threads=walk_threads)

        def on_level(lanes: int, threads: int, throttle=throttle) -> None:
            throttle.set_level(lanes, threads)
            scan_now.BOARD.update(allowed=int(lanes))   # 진행 보기의 '지금 허용'

        guard = loadguard.LoadGuard(
            effective_parallel, walk_threads, settings, mode=mode_of(bool(daytime), bool(weekend_night)),
            daytime=bool(daytime), day_hours=None if daytime else working_hours(settings, clock),
            on_level=on_level, journal=loadguard.Journal(data_dir, run_id))
        guard_loop = loadguard.GuardLoop(
            guard, _new_guard_meter([account.path for account in config_module.enabled_accounts(config)]),
            on_sample=lambda current: scan_now.BOARD.update(guard=current.board()))

    # 몫마다 따로 모은다 - 돌리는 쪽이 '다 끝났나' 를 제 몫의 결과 수로 본다.
    parts: List[List[AccountOutcome]] = [list(skipped)]
    status = STATUS_COMPLETED
    failure = ""        # 실행째 예외면 그 글 (`scan_runs.end_note`)
    # 체크포인트 하나가 끝날 때마다 CPU 점유를 표본으로 모은다 (작은 파일
    # 두 개를 읽는 것이 전부라 재는 행위가 부하가 되지는 않는다).
    load = loadstat.Accumulator()
    active = _ActiveCounter()
    # 1분마다 터미널·로그에 부하 한 줄 (`loadwatch`), 5분마다 표본을 DB 로.
    total = len(accounts) + len(skipped)
    watch = loadwatch.Watch(
        settings, progress=lambda: (active(), sum(len(part) for part in parts), total),
        mode="낮" if daytime else "밤", night=not daytime,
        note=guard.note if guard is not None else None,
    )
    saver = _LoadSaver(data_dir, run_id)

    def on_server_sample(sample) -> None:
        watch(sample)
        scan_now.BOARD.server_sample(sample, watch.verdict())
        saver.maybe()

    recorder = _new_recorder(settings, load, active, on_server_sample,
                             account_paths=[account.path for account in config_module.enabled_accounts(config)])
    saver.recorder = recorder
    with scan_store.patient_session(data_dir) as conn:
        try:
            # 끝을 적지 못하고 끊긴 앞 실행 - 잠금은 우리가 쥐었으니 살아 있을 수 없다.
            try:
                scan_store.close_dead_runs(conn, run_id)
            except Exception:  # 앞 실행의 기록을 못 고쳐도 이 밤은 돈다
                logger.warning("끊긴 앞 실행의 기록을 닫지 못했습니다", exc_info=True)
            scan_store.start_run(conn, run_id, triggered_by)
            if only:
                scan_store.record_picked(conn, run_id, len(set(only)))
            scan_store.record_parallelism(conn, run_id, effective_parallel, weekend_night,
                                          mode=mode_of(bool(daytime), bool(weekend_night)), threads=walk_threads)
            # 요약 '지난밤' - 어느 계정을 어느 몫 · 갈래로 왜 그 차례에 (`scan_store.run_accounts`)
            try:
                scan_store.run_accounts.plan(conn, run_id, _plan_rows(ranked, phases, lane_counts, skipped))
            except Exception:  # 기록 실패가 스캔을 막지 않는다
                logger.warning("지난밤 기록(차례)을 남기지 못했습니다", exc_info=True)
            if rootless:
                _journal_note(conn, run_id, [account.account_id for account in rootless],
                              scan_store.run_accounts.note_text(scan_store.run_accounts.NOTE_NO_ROOTS))
            # 진행 보기가 '무슨 스캔이 몇으로 어디를' 읽는 판 - 우리 몫도 몇 초마다 잰다.
            scan_now.BOARD.begin(
                data_dir, run_id, role=scan_now.ROLE_RUN, live=True, triggered_by=triggered_by,
                daytime=bool(daytime), weekend=bool(weekend_night), started_at=_utc_iso(local_now),
                mode=mode_of(bool(daytime), bool(weekend_night)),
                volumes=int(effective_parallel), allowed=int(effective_parallel),
                workers=max(1, int(settings.checkpoint_workers)), engine=str(settings.scan_engine),
                processes=bool(any_parallel and in_processes), accounts=int(total),
                skipped=len(skipped), guard=guard.board() if guard is not None else None,
                picked=[account.name for account in accounts if account.account_id in set(only)])
            # 기준값은 반드시 **스캔을 시작하기 전에** 잡는다. 이 표본이 없으면
            # 나중에 "스캔 때문에 튄 것"과 "원래 그랬던 것"을 구분할 수 없다.
            recorder.baseline(warmup_seconds=baseline_warmup_seconds)
            recorder.start()
            if guard_loop is not None:
                # 안전장치가 견줄 '쉴 때' 도 걸기 전에 (시험은 바탕 대기를 0 으로 부른다 - 그때는 기다리지 않는다)
                guard_loop.baseline(seconds=loadguard.BASE_SECONDS if baseline_warmup_seconds > 0 else 0.0,
                                    fallback=loadguard.fallback_reference(data_dir))
                guard_loop.start()

            deadline_reached = _deadline(settings, local_now, bypass_window, clock)

            # 잠금을 잃었으면(지워졌거나 다른 장비가 가져갔으면) 멈춘다 - 겹쳐 돌지 않게.
            stop_now = lambda: lock_lost() or scan_lock.is_stop_requested(data_dir, run_id)  # noqa: E731
            should_stop = stop_now

            for index, (phase, lanes) in enumerate(zip(phases, lane_counts)):
                if index:
                    # 앞 몫을 다 끝냈다 - 뒤 몫은 남은 시간에만.
                    if stop_now():
                        status = STATUS_STOPPED
                        break
                    if deadline_reached():
                        status = STATUS_PAUSED
                        break
                # 평일 밤은 프로젝트만 - 백업은 평일 낮에 (2026-12-18). 뒤 몫이 첫 몫일 때도 - 같은 밤 두 번째
                # 실행 (setup_cron 이 다시 띄움 등) 은 이 밤에 끝낸 프로젝트를 건너뛰어 백업만 남는다. 판 .18.3 은
                # 이 문을 둘째 몫 앞에만 두어 그때 백업이 밤에 돌았다 (2026-12-19).
                if phase[0].account_id in deferred_ids:
                    held = [account.account_id for account in phase]
                    if night_projects_only(daytime, settings, holiday):
                        logger.info("평일 밤은 프로젝트만 - 백업 %d개는 평일 낮에 잽니다", len(phase))
                        _journal_note(conn, run_id, held,
                                      scan_store.run_accounts.note_text(scan_store.run_accounts.NOTE_BACKUP_DAY))
                        break
                    # 주말 · 공휴일 구간은 프로젝트가 모두 바퀴를 끝낸 뒤에 (2026-12-20). 이 구간에 이미 끝낸
                    # 프로젝트는 건너뛴 것 (`parts[0]`) 이라 막지 않는다.
                    unfinished = (projects_unfinished(parts[-1])
                                  if holiday and strict_shift(daytime, settings) else [])
                    if unfinished:
                        logger.info("주말 · 공휴일 - 프로젝트 %d개가 바퀴를 못 끝내(%s) 백업 %d개는 열지 않습니다",
                                    len(unfinished), ", ".join(unfinished[:5]), len(phase))
                        _journal_note(conn, run_id, held, scan_store.run_accounts.note_text(
                            scan_store.run_accounts.NOTE_PROJECTS_FIRST, ", ".join(unfinished)))
                        break
                outcomes: List[AccountOutcome] = []
                parts.append(outcomes)
                if lanes > 1 and in_processes:
                    status = _run_accounts_in_processes(
                        data_dir, phase, settings, run_id,
                        _deadline_at(settings, local_now, bypass_window), should_stop,
                        outcomes, active, lanes, per_volume, throttle=throttle, urgent=urgent,
                    )
                elif lanes > 1:
                    status = _run_accounts_parallel(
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
                    )
                else:
                    # 하나씩 돌 때도 안전장치는 듣는다 - 멈춤과 스레드 수 (1x8 -> 1x4 -> …).
                    volume_gate = throttle.gate("상세 스캔", should_stop, deadline_reached) \
                        if throttle is not None else None
                    try:
                        status = _run_accounts_serial(
                            conn,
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
                _reconcile_journal(conn, run_id, outcomes)
                if status != STATUS_COMPLETED:
                    break
        except Exception as exc:  # 다음 실행이 체크포인트로 잇는다
            logger.exception("야간 상세 스캔 중 예외 발생")
            status = STATUS_ERROR
            failure = _note(scan_store.runs.END_ERROR, exc)
        finally:
            if guard_loop is not None:
                guard_loop.stop()
            if guard is not None:
                guard.close()
                if day_stats is not None:
                    day_stats.update(holds=guard.holds, held_seconds=guard.held_seconds,
                                     steps_down=guard.steps_down, lowest=guard.lowest_label(),
                                     top=loadguard.label(guard.top))
            # 기록기를 먼저 세운다. 스캔이 끝난 뒤의 표본은 "스캔 중"이 아니므로
            # 시계열에 섞이면 평균과 최고치를 함께 흐린다.
            recorder.stop()
            scan_now.BOARD.end()
            _close_journal(conn, run_id)
            scan_store.set_current_target(conn, run_id, None, None, None)
            scan_store.finish_run(conn, run_id, status, load=load.summary(),
                                  note=failure or _end_note(data_dir, run_id, status,
                                                          not _within_window(settings, local_now), lock_lost))
            _save_run_load(conn, run_id, recorder, settings)
    return status, [outcome for part in parts for outcome in part], effective_parallel


def picked_first(ranked, only: Sequence[str]) -> list:
    """고른 계정의 줄만 고른 차례로 - 뒤 몫으로 미루지 않는다 (`_fair_plan` 의 줄 꼴)."""

    rows = {row[0].account_id: row for row in ranked}
    return [(rows[account_id][0], False, scan_order.REASON_PICKED) for account_id in dict.fromkeys(only)
            if account_id in rows]


def _within_window(settings, moment: datetime) -> bool:
    return scan_window.is_within_window(moment, settings.detail_scan_window_start_hour,
                                        settings.detail_scan_window_end_hour, scan_window.weekend_through(settings))


def _end_note(data_dir: Path, run_id: str, status: str, by_day: bool, lock_lost: Callable[[], bool]) -> Optional[str]:
    """실행이 왜 끝났나 (`scan_runs.end_note`) - 다 돌았으면 None. 누가 멈췄는지는 중지 요청 파일이 안다. `by_day` 는
    밤 시간창 밖에서 시작했나 (`--full` 로 밤 세기를 준 낮 실행도)."""

    runs, text = scan_store.runs, scan_store.run_accounts.note_text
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
    with scan_store.session(data_dir) as conn:
        for account in accounts:
            state = scan_store.get_account_state(conn, account.account_id)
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
    state = notifications.load_notify_state(data_dir)
    sent = 0

    try:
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

    notifications.save_notify_state(data_dir, state)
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

    볼 수 있는 계정이 모두 이번 바퀴에 끝났으면 지금이 다음 바퀴의 시작이다. 아직
    남긴 적이 없으면 화면이 어림하던 값(가장 오래전 완료)을 남긴다. 경로를 못 본
    계정은 기다리지 않는다 - 경로가 돌아오기 전에는 잴 수 없다."""

    def moment(stamp):
        return scan_window.local_time_of(stamp) if stamp else None

    with scan_store.session(data_dir) as conn:
        stored = scan_store.get_meta(conn, PASS_STARTED_KEY)
        states = scan_store.account_states(conn)
        visible = [
            states.get(account.account_id) or scan_store.AccountScanState(account_id=account.account_id)
            for account in config_module.enabled_accounts(config)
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
        if visible and all(stamp is not None and stamp > begun for stamp in finished):
            start = _utc_iso(now or datetime.now())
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
