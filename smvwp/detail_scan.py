"""기준선(baseline) 스캔 엔진 - 디렉터리 단위 체크포인트, 시간 초과 시 하위
분할, 최선 노력 nice/ionice.

측정 방법은 두 가지 중에서 고른다 (`measure_tree`):

- `du -k` 를 실행한다 (예전부터의 방법).
- 파이썬 순회(`walker`)로 직접 걷는다. NFS 에서는 이쪽이 2배 이상 빠르다 -
  `du` 는 한 줄로 걸어 RPC 슬롯 128 중 1개만 쓰는데, 순회는 여러 요청을 동시에
  띄운다. 실기 실측(같은 트리, 찬 캐시): `du -sk` 75~88초 대 순회 36초.

둘의 결과 모양은 같다(`DuTreeOutcome` / `walker.WalkOutcome`). 크기도 같다 -
반입 장비의 실제 계정에서 두 방법의 합계가 정확히 일치하는 것을 확인했다.

DESIGN.md 1부 7절의 안전장치를 그대로 따른다:
- 디렉터리 단위 타임아웃을 넘기면 그 디렉터리를 포기하지 않고, 바로 아래
  자식 디렉터리들로 쪼개 다시 큐에 넣는다 (`_split_timed_out_directory`).
- `nice`/`ionice`는 있으면 쓰고 없으면 그냥 진행한다 - 우선순위 조정일 뿐
  처리량의 절대 상한이 아니라는 점을 문서에도, 여기 코드에도 남긴다
  (`build_priority_prefix`). **파이썬 순회에는 이 접두사가 듣지 않는다** -
  별도 프로세스가 아니기 때문이다. 낮추려면 cron 항목 자체를 `nice -n 10 ...`
  으로 건다.
- 이 모듈은 절대 쓰지 않는다. `du` 실행이든 파이썬 순회든 여는 것은
  `os.scandir`/`stat` 뿐이고, 모니터링 대상에 대한 읽기 전용 불변식은 어느
  엔진에서도 깨지지 않는다.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from . import answers, left_out, lock_log, procio, raw_names, scan_store, snapshots, sqlite_db, walker

logger = logging.getLogger(__name__)


_priority_prefix_cache: Optional[List[str]] = None

# 우선순위 낮추기를 아예 끄고 싶을 때 쓰는 환경변수 (반입 장비에서 원인을
# 가르는 데 쓴다 - 이 값을 주고 되면 원인은 nice/ionice 쪽이다).
DISABLE_PRIORITY_ENV = "STORAGE_MANAGER_NO_NICE"


# 스냅샷/백업 산출물 디렉터리. 스캔에서 제외한다 - 규칙은 `snapshots` 한 곳에 있다
# (이름이 꼭 이것이거나 `.snapshot` 으로 시작하면). 이 이름은 예전 호출 쪽을 위해 남긴다.
SNAPSHOT_DIR_NAMES = snapshots.NAMES


def _prefix_works(prefix: List[str]) -> bool:
    """접두사를 실제로 한 번 실행해 본다.

    `shutil.which`는 파일이 있는지만 본다. 그런데 `ionice -c3`은 커널/정책에
    따라 **설치돼 있어도 권한 오류로 실패**할 수 있고, 그러면 접두사가 붙은
    `du`가 통째로 exit 1로 죽는다 (du는 실행조차 안 된다). 스캔이 시작하자마자
    전부 실패하는 모습이 되므로, 있는지가 아니라 되는지를 확인해야 한다."""

    if not prefix:
        return True
    try:
        proc = procio.run_utf8(prefix + ["true"], timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def build_priority_prefix(force_recheck: bool = False) -> List[str]:
    """가능하면 `nice`/`ionice`로 우선순위를 낮춰 실행한다. 못 쓰면 빈 리스트를
    반환해 그냥 `du`를 직접 실행한다 - 있으면 좋고 없어도 동작은 해야
    한다 (하드 상한이 아니라 최선 노력).

    **`du` 엔진에서만 쓰인다.** 기본인 파이썬 순회는 이 프로세스 안에서
    도므로 붙일 자리가 없고, 그쪽은 cron 줄 자체에 건다 (`setup_cron.csh`).

    ionice가 실패하는 장비에서도 스캔은 돌아야 하므로, 둘을 한 벌로 검사하지
    않고 **하나씩 떼어 내며** 되는 조합을 찾는다."""

    global _priority_prefix_cache
    if _priority_prefix_cache is not None and not force_recheck:
        return _priority_prefix_cache

    if os.environ.get(DISABLE_PRIORITY_ENV):
        _priority_prefix_cache = []
        return _priority_prefix_cache

    ionice = ["ionice", "-c3"] if shutil.which("ionice") else []
    nice = ["nice", "-n", "19"] if shutil.which("nice") else []

    # 둘 다 -> ionice만 빼고 -> 둘 다 빼고 순으로 물러난다.
    for candidate in (ionice + nice, nice, []):
        if _prefix_works(candidate):
            _priority_prefix_cache = candidate
            return _priority_prefix_cache

    _priority_prefix_cache = []
    return _priority_prefix_cache


def reset_priority_prefix() -> None:
    """캐시를 비운다 (테스트/재검사용)."""

    global _priority_prefix_cache
    _priority_prefix_cache = None


def _is_permission_error(stderr: str) -> bool:
    """읽기 권한이 없어서 난 오류인지.

    권한 문제는 '고장'이 아니라 '이 사용자로는 볼 수 없는 영역'이라는 뜻이라,
    사용자에게 다르게 안내해야 한다 (관리자에게 권한을 요청하거나 대상에서
    빼면 되는 일이지, 앱이나 설정이 잘못된 것이 아니다)."""

    lowered = (stderr or "").lower()
    return "permission denied" in lowered or "허가 거부" in (stderr or "")


def is_snapshot_dir(name: str) -> bool:
    return snapshots.is_snapshot_dir(name)


@dataclass
class DuTreeOutcome:
    """`du -k` 한 번의 결과.

    `entries`는 `(경로, KB)` 목록이고 **출력된 것은 모두 완료된 값**이다.
    `du`는 깊이 우선으로 돌면서 디렉터리를 다 센 뒤에 그 줄을 찍기 때문에,
    중간에 죽어도 이미 나온 줄은 신뢰할 수 있다. 이 성질 덕분에 시간 초과가
    나도 그때까지의 작업을 버리지 않는다.
    """

    entries: List["tuple"] = None
    # 순회 엔진이 곁다리로 모은 `(KB, 경로)` 큰 파일 목록. `du` 엔진은 비운다 -
    # `du` 는 디렉터리 합계만 주므로 파일 하나하나를 알 방법이 없다.
    largest_files: List["tuple"] = None
    # 바로 든 파일이 많은 폴더 `(KB, 경로, 파일 수)` (`walker`). `du` 엔진은 비운다.
    largest_dirs: List["tuple"] = None
    # 검증 파일 (`verify_files.Hit`, `walker`). `du` 엔진은 비운다 - 이름을 안 본다.
    verify_files: List = None
    root_size_kb: Optional[int] = None
    completed: bool = False      # 루트까지 찍혔는가 (=서브트리 전체 완료)
    timed_out: bool = False
    # 안전 중지로 끊겼다 (순회 엔진만 - `du` 는 폴더를 다 잰 뒤에 멈춘다). `timed_out` 도 참.
    stopped: bool = False
    # 답 없는 저장소에 붙들린 스레드를 두고 나왔다 (순회 엔진만, `walker.STUCK_SECONDS`)
    stuck: bool = False
    partial: bool = False        # 권한 등으로 일부를 못 읽었는가
    error_message: Optional[str] = None
    # 순회 엔진이 경로마다 곁다리로 모은 것 (`walker.WalkOutcome.details`). `du` 엔진은
    # 비운다 - 합계 말고는 알 방법이 없다.
    details: dict = None
    # 파일 주인별 `{uid: (KB, 파일 수)}` (`walker.WalkOutcome.owners`). `du` 엔진은 비운다.
    owners: dict = None
    # 합계에 들지 않은 곳 (`left_out.Row`) 과 바로 든 파일 `(수, KB)` (`walker.WalkOutcome`). `du` 엔진은 못 읽은 것만,
    # 바로 든 파일은 모른다.
    left_out: List = None
    loose: Optional["tuple"] = None
    # 순회가 센 것 (`walker.WalkOutcome` 의 같은 이름) - 읽은 파일 · 폴더, 기억에서 꺼낸 파일, 측정 단위로 낸 파일.
    # `du` 는 합계만 주므로 모른다 (None).
    file_count: Optional[int] = None
    dir_count: Optional[int] = None
    kept_files: Optional[int] = None
    measured_files: Optional[int] = None
    parked_seconds: float = 0.0  # 부하 안전장치로 모두 선 시간

    def __post_init__(self):
        if self.entries is None:
            self.entries = []
        if self.largest_files is None:
            self.largest_files = []
        if self.largest_dirs is None:
            self.largest_dirs = []
        if self.verify_files is None:
            self.verify_files = []
        if self.details is None:
            self.details = {}
        if self.owners is None:
            self.owners = {}
        if self.left_out is None:
            self.left_out = []


def du_tree_command(path: str, max_depth: int) -> List[str]:
    """`du -k --max-depth=N` argv.

    **`-s`를 쓰지 않는 것이 이 설계의 핵심이다.** `du -sk`는 숫자 하나만
    돌려주므로, 시간이 오래 걸려 중간에 끊기면 얻는 것이 전혀 없고 하위로
    쪼개서 **같은 파일을 처음부터 다시** 걸어야 했다. 한 단계 쪼갤 때마다 그
    서브트리를 한 번 더 걷는 셈이었다.

    `-s`를 빼면 한 번 걷는 동안 **모든 하위 디렉터리 크기가 함께** 나온다.
    실측(같은 트리, warm cache): 개별 `du -sk` 6회가 131ms에 최상위 6개
    합계를 주는 동안, `du -k` 1회는 191ms에 283개 디렉터리를 준다.

    `--max-depth`로 **출력만** 제한한다. 크기 계산은 그대로 전체를 돌기 때문에
    루트 값은 정확하고, DB에 쌓이는 행 수만 통제된다 (DESIGN 1부 2-5
    "자체 비대화 방지").
    """

    command = ["du", "-k", f"--max-depth={max_depth}"] + snapshots.du_excludes()
    command += ["--", path]
    return command


def _parse_du_tree(stdout: str) -> List["tuple"]:
    """`du -k` 출력을 `(경로, KB)` 목록으로. 깨진 줄은 조용히 건너뛴다."""

    entries = []
    for line in (stdout or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("	", 1)
        if len(parts) != 2:
            parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        try:
            size_kb = int(parts[0])
        except ValueError:
            continue
        entries.append((parts[1].strip(), size_kb))
    return entries


# `du` 가 찍은 경로를 우리가 준 경로와 견주고 다시 묻는다 - UTF-8 이 아닌 이름도 바이트 그대로 (`raw_names`).
_NAME_ERRORS = "surrogateescape"


def run_du_tree(path: str, timeout_seconds: int, max_depth: int = 3) -> DuTreeOutcome:
    """서브트리 하나를 한 번의 `du -k`로 잰다.

    시간 초과여도 그때까지 출력된 디렉터리는 **완료된 값**이므로 살려서
    돌려준다 (`DuTreeOutcome.entries`). 예전에는 이 경우 15분이 통째로
    버려졌다."""

    prefix = build_priority_prefix()
    command = du_tree_command(path, max_depth)
    timed_out = False
    try:
        proc = procio.run_utf8(prefix + command, timeout=timeout_seconds, errors=_NAME_ERRORS)
        stdout, stderr, returncode = proc.stdout, proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        # 죽이기 전까지 찍힌 줄은 그대로 쓸 수 있다 (위 docstring 참고).
        timed_out = True
        stdout = _decode_stream(exc.stdout)
        stderr = _decode_stream(exc.stderr)
        returncode = None
    except FileNotFoundError:
        return DuTreeOutcome(error_message="du 명령을 찾을 수 없습니다")

    entries = _parse_du_tree(stdout)

    # 접두사(nice/ionice)가 못 도는 장비에서는 du가 실행조차 안 된다.
    # 결과가 하나도 없고 시간 초과도 아니면 접두사 없이 한 번 더 해 본다.
    if not entries and not timed_out and prefix and returncode not in (0, None):
        try:
            bare = procio.run_utf8(command, timeout=timeout_seconds, errors=_NAME_ERRORS)
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            bare = None
            stdout = _decode_stream(exc.stdout)
            entries = _parse_du_tree(stdout)
        except FileNotFoundError:
            return DuTreeOutcome(error_message="du 명령을 찾을 수 없습니다")
        if bare is not None:
            entries = _parse_du_tree(bare.stdout)
            stderr, returncode = bare.stderr, bare.returncode
            if entries:
                global _priority_prefix_cache
                _priority_prefix_cache = []

    if not entries:
        message = (stderr or "").strip()
        if timed_out:
            return DuTreeOutcome(
                timed_out=True,
                error_message=f"{timeout_seconds}초 안에 첫 결과도 나오지 않았습니다",
            )
        if _is_permission_error(message):
            return DuTreeOutcome(
                error_message=f"읽기 권한이 없어 크기를 잴 수 없습니다: {message}"
            )
        return DuTreeOutcome(error_message=message or f"du exit={returncode}")

    # 루트 줄은 서브트리를 다 센 뒤에야 찍힌다 - 그게 있으면 완주한 것이다.
    root = _find_root_entry(entries, path)
    completed = root is not None and not timed_out
    folder = path.rstrip("/")
    finished = None if completed else [entry for entry, _kb in entries if os.path.dirname(entry.rstrip("/")) == folder]
    return DuTreeOutcome(
        entries=entries,
        root_size_kb=root,
        completed=completed,
        timed_out=timed_out,
        partial=bool(returncode) and _is_permission_error(stderr or ""),
        error_message=(stderr or "").strip() or None,
        left_out=left_out.from_du(folder, stderr, finished),
    )


ENGINE_DU = "du"
ENGINE_PYTHON = "python"
def measure_tree(
    path: str,
    timeout_seconds: int,
    max_depth: int = 3,
    engine: str = ENGINE_DU,
    workers: int = 1,
    cold_days: int = 180,
    deep_min_kb: Optional[int] = None,
    run_min_kb: Optional[int] = None,
    watch_names=None,
    names=None,
    stop=None,
    verify=None,
    memo=None,
    hold=None,
    begun=None,
) -> DuTreeOutcome:
    """서브트리 하나를 잰다. 결과 모양은 엔진과 무관하게 같다.

    `stop` ('멈출까?') 은 순회 엔진만 걷는 중에 몇 초마다 묻는다 (`walker.STOP_CHECK_SECONDS`).
    `du` 는 폴더를 다 잰 뒤 폴더 사이에서만 멈춘다. 부하 안전장치의 `hold` ('지금 몇 스레드?',
    `loadguard`) 도 순회 엔진만 1초마다 듣는다 - `du` 는 폴더 사이에서만 (`loadwatch.VolumeGate`).

    `names` (`search_index.Chunk`) 는 순회 엔진만 듣는다 - 읽은 디렉터리의 이름을 넘긴다.
    `memo` (`dir_memo.Memo`, 백업 계정) 도 순회 엔진만 - 시각이 그대로인 폴더는 다시 읽지 않는다.
    `begun` 은 걷기 전에 그 순회를 받는다 (`reading` - 도는 중에 '여기까지 몇 개').

    `cold_days`, `deep_min_kb`, `run_min_kb`, `watch_names` 는 순회 엔진만 듣는다
    (오래된 것의 기준, 깊이 제한 아래라도 남길 폴더의 크기 - 어디서나 / run 안에서,
    깊이와 무관하게 남길 폴더 이름) - `du` 는 합계만 준다.

    ## 두 엔진의 차이 (고르기 전에 알아야 할 것)

    `du` 는 별도 프로세스라 `nice`/`ionice` 로 우선순위를 낮출 수 있다. 파이썬
    순회는 이 프로세스 안에서 도므로 그 접두사가 듣지 않는다 - 낮추고 싶으면
    cron 항목 자체를 `nice -n 10 ...` 로 걸어야 한다.

    대신 순회는 요청을 동시에 여러 개 띄워 NFS 의 왕복 지연을 감춘다. 야간에
    사람이 없다는 전제에서는 이쪽이 목적에 맞다 - 빨리 끝나는 것이 곧 아침에
    걸치지 않는 것이다.

    시간 초과 시 부분 결과를 살리는 성질은 둘 다 같다. `du` 는 디렉터리를 다
    센 뒤에 그 줄을 찍기 때문이고, 순회는 완료 표시가 붙은 노드만 내보내기
    때문이다.
    """

    if engine == ENGINE_PYTHON:
        outcome = walker.walk_tree(
            path,
            timeout_seconds=timeout_seconds,
            max_depth=max_depth,
            workers=workers,
            exclude=snapshots.is_snapshot_dir,
            cold_days=cold_days,
            deep_min_kb=deep_min_kb,
            run_min_kb=run_min_kb,
            watch_names=watch_names,
            names=names,
            should_stop=stop,
            verify=verify,
            memo=memo,
            hold=hold,
            begun=begun,
        )
        return DuTreeOutcome(
            details=outcome.details,
            owners=outcome.owners,
            entries=outcome.entries,
            largest_files=outcome.largest_files,
            largest_dirs=outcome.largest_dirs,
            verify_files=outcome.verify_files,
            root_size_kb=outcome.root_size_kb,
            completed=outcome.completed,
            timed_out=outcome.timed_out,
            stopped=outcome.stopped,
            stuck=outcome.stuck,
            partial=outcome.partial,
            error_message=outcome.error_message,
            left_out=outcome.left_out,
            loose=outcome.loose,
            file_count=outcome.file_count,
            dir_count=outcome.dir_count,
            kept_files=outcome.kept_files,
            measured_files=outcome.measured_files,
            parked_seconds=outcome.parked_seconds,
        )
    return run_du_tree(path, timeout_seconds, max_depth=max_depth)


_OWNER_NAMES: dict = {}


def owner_name(uid) -> str:
    """uid 를 사용자 이름으로 (이 장비의 계정 정보). 모르면 숫자 그대로.

    NIS/LDAP 면 조회가 네트워크라 사람마다 한 번만 묻고 기억한다."""

    if uid in _OWNER_NAMES:
        return _OWNER_NAMES[uid]
    try:
        import pwd

        name = pwd.getpwuid(int(uid)).pw_name
    except (ImportError, KeyError, ValueError, OverflowError):
        name = str(uid)
    _OWNER_NAMES[uid] = name
    return name


def _decode_stream(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors=_NAME_ERRORS)
    return str(raw)


def _find_root_entry(entries: List["tuple"], path: str) -> Optional[int]:
    """루트 경로의 크기. `du`가 인자를 그대로 되돌려주므로 문자열로 맞춘다."""

    normalized = path.rstrip("/")
    for entry_path, size_kb in reversed(entries):
        if entry_path.rstrip("/") == normalized:
            return size_kb
    return None


def list_immediate_subdirs(path: str, skip_snapshots: bool = True) -> List[str]:
    """분할 시 다음 큐에 넣을 바로 아래 자식 디렉터리 목록. 권한 오류 등은
    조용히 빈 리스트로 처리한다 (그 지점에서는 더 쪼갤 수 없다는 뜻).

    `skip_snapshots`면 `.snapshot` 같은 스냅샷 디렉터리를 뺀다."""

    try:
        with os.scandir(path) as entries:
            return sorted(
                entry.path
                for entry in entries
                if entry.is_dir(follow_symlinks=False)
                and not (skip_snapshots and is_snapshot_dir(entry.name))
            )
    except OSError:
        return []


# 계정마다 그 실행에서 시간을 어디에 썼나 (`scan_store.run_accounts.Clock`) - 체크포인트마다 걷기 ·
# 넣기 · 잠김 쉼을 더한다. 2026-12-18 사용자 "수십 테라 몇 개 계정 정도는 하루 만에 돌 거란 기대 -
# 색인이나 다른 기능 때문인지도 확인". 부하 시험은 걷기만 잰다 - 실제 밤이 그보다 느리면 어디서
# 잃는지가 이것으로 보인다. 같은 계정을 같은 프로세스의 스레드 여럿이 더하므로 잠금 안에서.
@dataclass
class _Reading:
    """재는 중인 계정 하나 - 시계와 지금 걷는 순회들."""

    clock: "scan_store.run_accounts.Clock"
    paused: Optional[Callable[[], float]]     # 안전장치로 선 시간 (`loadwatch.VolumeGate.paused`)
    paused_before: float                      # 이 계정을 시작할 때의 그것
    walks: Dict["walker.ParallelWalker", float] = field(default_factory=dict)   # 순회 -> 걷기 시작한 때

    def held(self) -> float:
        return max(0.0, self.paused() - self.paused_before) if self.paused is not None else 0.0


_CLOCKS: Dict[str, _Reading] = {}
_CLOCK_LOCK = threading.Lock()


def begin_clock(account_id: str, paused: Optional[Callable[[], float]] = None) -> "scan_store.run_accounts.Clock":
    """계정 하나를 재기 시작했다. `paused` 는 그 갈래가 지금까지 안전장치로 선 시간 - 시작한 뒤의 몫만 센다."""

    clock = scan_store.run_accounts.Clock()
    before = paused() if paused is not None else 0.0
    with _CLOCK_LOCK:
        _CLOCKS[account_id] = _Reading(clock, paused, before)
    return clock


def take_clock(account_id: str) -> Optional["scan_store.run_accounts.Clock"]:
    """모은 것을 꺼낸다 (다시 꺼내면 None)."""

    with _CLOCK_LOCK:
        entry = _CLOCKS.pop(account_id, None)
        if entry is None:
            return None
        entry.clock.held_seconds = entry.held()
        return entry.clock


def clock_add(account_id: Optional[str], walk: float = 0.0, save: float = 0.0, wait: float = 0.0,
              note: str = "") -> None:
    with _CLOCK_LOCK:
        entry = _CLOCKS.get(account_id)
        if entry is None:
            return
        clock = entry.clock
        clock.walk_seconds += walk
        clock.save_seconds += save
        clock.wait_seconds += wait
        if note and not clock.note:
            clock.note = note


def _walk_begun(account_id: Optional[str], walk: "walker.ParallelWalker") -> None:
    with _CLOCK_LOCK:
        if account_id in _CLOCKS:
            _CLOCKS[account_id].walks[walk] = time.monotonic()


def _walk_ended(account_id: Optional[str], walks: List["walker.ParallelWalker"], seconds: float,
                outcome: Optional[DuTreeOutcome]) -> None:
    """폴더 하나를 다 걸었다 - 걷던 순회를 내리고 센 것을 시계에 (한 번에 - `reading` 이 두 번 세지 않게).

    안전장치로 선 동안은 걸은 시간이 아니다. `outcome` 이 None 이면 걷다 예외가 났다."""

    with _CLOCK_LOCK:
        entry = _CLOCKS.get(account_id)
        if entry is None:
            return
        for walk in walks:
            entry.walks.pop(walk, None)
        if outcome is None:
            return
        clock = entry.clock
        clock.walk_seconds += max(0.0, seconds - outcome.parked_seconds)
        if outcome.file_count is None:
            return                     # `du` - 파일 수를 모른다
        clock.items += outcome.file_count + int(outcome.dir_count or 0)
        clock.files = (clock.files or 0) + outcome.file_count
        clock.kept_files = (clock.kept_files or 0) + int(outcome.kept_files or 0)
        clock.measured_files = (clock.measured_files or 0) + int(outcome.measured_files or 0)


def reading() -> Dict[str, dict]:
    """이 프로세스가 재는 중인 계정마다 '여기까지 몇 개를 얼마 동안' - 걷는 중인 폴더까지 (`scan_now` 가 싣는다).

    끝 줄(`run_accounts.ended`)은 계정을 끝내야 생긴다. 그때까지 창은 끝낸 폴더의 것밖에 몰라, 큰 폴더 하나를 15분째
    읽는 동안 '0개' 였을 것이다."""

    out = {}
    with _CLOCK_LOCK:
        now = time.monotonic()
        for account_id, entry in _CLOCKS.items():
            clock = entry.clock
            told = {"files": clock.files or 0, "items": clock.items, "kept": clock.kept_files or 0,
                    "measured": clock.measured_files or 0, "walk": clock.walk_seconds, "held": entry.held()}
            for walk, since in entry.walks.items():
                files, folders, _kb = walk.seen()
                told["files"] += files
                told["measured"] += files
                told["items"] += files + folders
                told["kept"] += walk.kept_files()
                told["walk"] += max(0.0, now - since - walk.parked())
            out[account_id] = told
    return out


def _account_of(checkpoint) -> Optional[str]:
    try:
        return checkpoint["account_id"]
    except (KeyError, IndexError, TypeError):
        return None


def process_one_checkpoint(
    conn,
    checkpoint,
    timeout_seconds: int,
    max_depth: int = 3,
    generation: int = None,
    engine: str = ENGINE_DU,
    workers: int = 1,
    cold_days: int = 180,
    deep_min_kb: Optional[int] = None,
    run_min_kb: Optional[int] = None,
    watch_names=None,
    names=None,
    stop=None,
    verify=None,
    memo=None,
    hold=None,
    budget=None,
) -> str:
    """체크포인트 하나(서브트리 하나)를 처리하고 상태 문자열을 반환한다.

    합계에 들지 않은 곳 (`left_out`) 은 잰 것과 같은 트랜잭션에 이름으로 남긴다 - `budget` (`left_out.Budget`) 이 있으면
    그 계정의 몫까지만.

    `stop` ('멈출까?' - 안전 중지 · 잠금 잃음) 이 걷는 중에 참이 되면 시간 초과와 같은 길로 접는다 -
    끝난 하위 폴더는 남기고 남은 자식만 다시 큐에. 끝난 것이 하나도 없으면 오류가 아니라 대기로
    둔다 (다음 실행이 처음부터 잰다).

    `names` (`search_index.Collector`) 가 있으면 순회가 본 이름을 이 체크포인트의 조각으로
    남긴다 (`_finish_names` - 끊겼으면 다시 잴 폴더 안의 것은 뺀다).

    `memo` (`dir_memo.Store`, 백업 계정) 가 있으면 이 서브트리의 폴더 기억을 읽어 걷고, 걷고 나서
    다시 읽은 폴더를 남긴다 - 끊겼어도 (읽은 폴더의 기억은 그대로 맞다). 순회 엔진만.

    예전에는 `du -sk`로 **숫자 하나**만 받았다. 그래서 시간 초과가 나면 그때까지
    쓴 시간이 통째로 버려지고, 하위로 쪼개서 같은 파일을 처음부터 다시 걸어야
    했다 - 한 단계 쪼갤 때마다 그 서브트리를 한 번 더 걷는 셈이었다.

    이제 `du -k` 한 번으로 서브트리 전체를 받는다. 시간 초과가 나도 **이미
    출력된 디렉터리는 완료된 값**이므로 저장하고, 아직 안 나온 자식만 다시
    큐에 넣는다. 버려지는 작업이 없다.
    """

    generation = generation if generation is not None else checkpoint["generation"]
    path = raw_names.real(checkpoint["path"])      # 여기부터는 파일시스템에 묻는 이름 (DB 의 것은 `raw_names.stored`)

    # 예전 규칙(이름이 꼭 `.snapshot`)으로 깔린 스냅샷 체크포인트 - 재지 않고 끝낸다. 스캔을
    # 시작할 때 걷어내지만(`scan_store.drop_snapshot_rows`) 그 사이 깔린 것이 있을 수 있다.
    if snapshots.is_snapshot_dir(os.path.basename(path.rstrip("/"))):
        return _write_retrying(conn, path, lambda: _mark_empty(conn, checkpoint, generation))

    # 이름 목록과 폴더 기억은 덤이다 - 그쪽이 안 돼도 크기는 잰다 (`_extra`)
    chunk = walk_memo = None
    if engine == ENGINE_PYTHON:
        if names is not None:
            chunk = _extra("이름 목록 조각 열기", path, lambda: names.chunk(checkpoint["id"]))
        if memo is not None:
            walk_memo = _extra("폴더 기억 읽기", path, lambda: memo.load(path))
    account_id = _account_of(checkpoint)
    walk_started = time.monotonic()
    walks: List[walker.ParallelWalker] = []
    outcome = None

    def begun(walk) -> None:
        walks.append(walk)
        _walk_begun(account_id, walk)

    try:
        outcome = measure_tree(
            path, timeout_seconds, max_depth=max_depth, engine=engine, workers=workers,
            cold_days=cold_days, deep_min_kb=deep_min_kb,
            run_min_kb=run_min_kb, watch_names=watch_names, names=chunk, stop=stop,
            verify=verify if engine == ENGINE_PYTHON else None,
            memo=walk_memo, hold=hold if engine == ENGINE_PYTHON else None, begun=begun,
        )
    except BaseException:
        if chunk is not None:
            _extra("이름 목록 조각 버리기", path, chunk.discard)
        raise
    finally:
        _walk_ended(account_id, walks, time.monotonic() - walk_started, outcome)
    if walk_memo is not None:
        _extra("폴더 기억 남기기", path, lambda: memo.save(walk_memo))
        if walk_memo.reused:
            logger.info("폴더 기억 %s: %d개 중 %d개는 그대로라 다시 읽지 않았습니다", path,
                        walk_memo.read + walk_memo.reused, walk_memo.reused)
    if getattr(outcome, "stopped", False) and not outcome.completed and not outcome.entries:
        # 멈춰서 끊겼고 끝난 하위 폴더가 없다 - 잰 것이 없을 뿐 실패가 아니다. 시간 초과 길로
        # 보내면 하위 폴더가 없는 폴더는 '15분 안에 안 끝남' 오류가 된다.
        if chunk is not None:
            _extra("이름 목록 조각 버리기", path, chunk.discard)
        return scan_store.STATUS_PENDING
    # 이름 조각은 잰 것을 저장(커밋)하기 **전에** 제 이름으로 바꾼다 - 저장이 실패하면 이
    # 체크포인트는 대기로 남아 다시 재고, 같은 조각을 새로 쓴다.
    _finish_names(chunk, path, outcome)

    if not outcome.root_size_kb and not outcome.timed_out and not os.path.lexists(path):
        # 큐에 넣은 뒤 디렉터리가 사라졌다 (낮 동안 지워졌거나, 어젯밤 남긴
        # 체크포인트). 잴 것이 없는 것이지 실패가 아니다 - 예전에는 '크기를 재지
        # 못한 경로' 로 남았고, 화면과 문서는 그것을 권한 문제처럼 안내했다.
        # 잰 값이 없을 때만 확인하므로 정상 경로에는 비용이 없다. 위 폴더가 먼저 남긴 그 아래
        # 줄(시간 초과로 끊긴 잼)도 걷어낸다 - 없는 폴더의 run 이 run 합계에만 남았다.
        return _write_retrying(conn, path, lambda: _mark_empty(conn, checkpoint, generation))

    # 잰 것과 체크포인트의 상태 표시를 **한 트랜잭션**에 넣는다.
    #
    # 예전에는 폴더·큰 파일·사람별·상태 표시가 저마다 커밋했다. 사람별 합계는 더하는
    # 것이라, 그것을 커밋한 뒤 상태 표시 전에 프로세스가 죽으면(야간 창 끝의 kill, 장비
    # 재시작) 그 체크포인트를 다시 재며 같은 몫을 한 번 더 더했다. '쪼갰다' 표시와 자식
    # 넣기 사이도 같았다 - 표시만 남으면 그 아래를 이 바퀴에서 아무도 재지 않는다.
    # 덤으로 NFS 위 커밋(저널 왕복)이 체크포인트마다 넷에서 하나로 준다.
    #
    # 주인 이름(NIS/LDAP)과 끊긴 폴더의 바로 아래 목록(NFS)은 그 트랜잭션 **밖에서** 먼저 읽는다
    # (`_save_inputs`). 예전에는 DELETE · INSERT 뒤에 물어 그동안 스캔 DB 쓰기 잠금을 쥔 채였다 -
    # 다른 볼륨 프로세스 · 수집기 · 창이 그만큼 기다렸다 (2026-12-13 검토). 잠겨 다시 할 때도
    # 다시 묻지 않는다.
    save_started = time.monotonic()
    try:
        owner_names, subdirs = _save_inputs(path, outcome)
        left = _left_rows(path, outcome, subdirs, budget)
        return _write_retrying(
            conn, path, lambda: _save_outcome(conn, checkpoint, outcome, generation, timeout_seconds,
                                              owner_names, subdirs, left), account_id=account_id)
    finally:
        clock_add(account_id, save=time.monotonic() - save_started)


# 잰 것을 넣으려는데 스캔 DB 가 잠겨 있으면(남이 쓰기 잠금을 `CONNECT_TIMEOUT_SECONDS` 넘게 쥠)
# 이만큼 쉬고 다시 한다. 다 써도 안 되면 예전처럼 그 계정을 멈춘다 (체크포인트는 대기로 남아
# 다음 실행이 잇는다).
#
# 2026-12-08 실기 `E-05M73-DXHK6-QNKAN` - 볼륨 프로세스 여럿이 같은 NFS 위 DB 에 쓰다가
# `mark_done` 의 commit 이 잠김으로 끝났고, 그 계정은 그 밤 거기서 멈췄다. 몇 분씩 잰 것을
# 버리고. 넣는 것은 한 트랜잭션이라 되돌린 뒤 다시 해도 두 번 더해지지 않는다.
SAVE_RETRY_WAITS = (5.0, 15.0, 30.0, 60.0)
_sleep = time.sleep


def _extra(what: str, path: str, call):
    """덤으로 하는 일 하나 - 실패해도 크기 재기는 그대로 간다 (그때는 None)."""

    try:
        return call()
    except Exception:
        logger.warning("%s 실패 (크기는 그대로 잽니다): %s", what, path, exc_info=True)
        return None


def _mark_empty(conn, checkpoint, generation) -> str:
    scan_store.drop_rows_under(conn, checkpoint["account_id"], generation, checkpoint["path"])
    scan_store.mark_done(conn, checkpoint["id"], size_kb=0)
    return scan_store.STATUS_DONE


def _write_retrying(conn, path: str, write, account_id: Optional[str] = None):
    """`write()` 를 한 트랜잭션으로. 잠겨서(또는 저장소가 삐끗해 - `sqlite_db.passes`) 못 하면 되돌리고 쉬었다
    다시 (`SAVE_RETRY_WAITS`). 쉰 시간은 그 계정의 시계에 (`clock_add`)."""

    waits = list(SAVE_RETRY_WAITS)
    attempt = 0
    while True:
        attempt += 1
        try:
            return write()
        except BaseException as exc:
            # 반쯤 넣은 것을 남기지 않는다 - 부르는 쪽이 이 연결로 다음 것을 커밋하면
            # 함께 실려 버린다. commit 이 잠겨 못 끝났으면 잠금을 쥔 채라 바로 놓아야 한다.
            sqlite_db.let_go(conn)
            if not waits or not sqlite_db.passes(exc):
                raise
            wait = waits.pop(0)
            shown = raw_names.stored(path)
            if sqlite_db.is_busy(exc):
                logger.warning("잰 것을 넣으려는데 스캔 DB 가 잠겨 있습니다 - %.0f초 뒤 다시 (%d/%d): %s",
                               wait, attempt, len(SAVE_RETRY_WAITS), shown)
                lock_log.write(getattr(conn, "data_dir", None), lock_log.WAIT, db=getattr(conn, "db_label", ""),
                               op="save", path=shown, seconds=wait, thread=threading.current_thread().name)
            else:
                logger.warning("잰 것을 스캔 DB 에 넣지 못했습니다 (%s) - %.0f초 뒤 다시 (%d/%d): %s",
                               exc, wait, attempt, len(SAVE_RETRY_WAITS), shown)
            _sleep(wait)
            clock_add(account_id, wait=wait)


def _finish_names(chunk, path: str, outcome) -> None:
    """체크포인트 하나의 이름 조각을 닫는다. 실패해도 크기 스캔은 그대로 간다.

    끊겼으면(`timed_out`) 끝나지 못한 바로 아래 폴더 **안의** 이름은 뺀다 - 그 폴더는 새
    체크포인트가 다시 재며 또 적는다 (`_save_outcome` 의 `remaining` 과 같은 기준)."""

    if chunk is None:
        return
    from . import search_index

    try:
        if outcome.timed_out and not outcome.completed:
            finished = [entry_path for entry_path, _ in outcome.entries]
            chunk.finish(keep=search_index.keep_after_timeout(path, finished))
        else:
            chunk.finish()
    except Exception:      # OSError 만이 아니다 - 디스크가 차 잘린 조각은 EOFError · zlib.error 로도 온다
        logger.warning("이름 목록 조각을 남기지 못했습니다: %s", path, exc_info=True)
        _extra("이름 목록 조각 버리기", path, chunk.discard)


# 답 없는 저장소에 붙들렸던 폴더의 바로 아래 목록에서 첫 답을 기다리는 한도 (초, `answers.listed`).
LISTING_SECONDS = 60.0


def _save_inputs(path: str, outcome) -> "tuple[dict, Optional[List[str]]]":
    """잰 것을 넣기 전에 DB 밖에서 - `({uid: 이름}, 끊겼으면 바로 아래 폴더들 · 아니면 None)`."""

    uids = set(getattr(outcome, "owners", None) or ())
    uids.update(row.uid for row in getattr(outcome, "left_out", None) or () if row.uid is not None)
    names = {uid: owner_name(uid) for uid in uids}
    if not outcome.timed_out or outcome.completed:
        return names, None
    if not getattr(outcome, "stuck", False):
        return names, list_immediate_subdirs(path)
    # 걷다가 답 없는 저장소에 붙들렸다. 이 폴더는 답하면 남은 아래 폴더로 쪼갠다 - 탈난 곳만 남는다. 이 폴더도 답이
    # 없거나 쪼갤 것이 없으면 예외다: 부른 쪽이 맨 뒤에 한 번 더, 그래도면 '못 잼' (`nightly_scan._Troubled`).
    subdirs = answers.listed(path, lambda: list_immediate_subdirs(path), LISTING_SECONDS)
    if not _unmeasured(outcome, subdirs):
        raise answers.NoAnswer(walker.STUCK_SECONDS, path)
    return names, subdirs


def _left_rows(path: str, outcome, subdirs: Optional[List[str]], budget=None) -> list:
    """이 폴더에서 합계에 들지 않은 곳들 (`left_out.Row`) - 못 읽은 곳, 규칙으로 뺀 폴더, 그리고 끊겨서 아래 폴더로 나눠
    재는 폴더면 거기 바로 든 파일 (나뉜 조각 어디에도 안 든다)."""

    rows = list(getattr(outcome, "left_out", None) or ())
    count, size_kb = getattr(outcome, "loose", None) or (0, 0)
    if count and outcome.timed_out and not outcome.completed and (outcome.entries or _unmeasured(outcome, subdirs)):
        rows.append(left_out.Row(left_out.LOOSE, path, count=count, size_kb=size_kb))
    return budget.fit(path, rows) if budget is not None else rows


def _unmeasured(outcome, subdirs: Optional[List[str]]) -> List[str]:
    """끊긴 폴더의 바로 아래 가운데 아직 못 끝낸 것."""

    measured = {entry_path.rstrip("/") for entry_path, _ in outcome.entries}
    return [child for child in (subdirs or []) if child.rstrip("/") not in measured]


def _save_outcome(conn, checkpoint, outcome, generation, timeout_seconds, owner_names: dict,
                  subdirs: Optional[List[str]], left=()) -> str:
    """한 트랜잭션 안에서 넣기만 한다 - 네트워크로 묻는 것(`_save_inputs`)은 이미 끝났다."""

    account_id = checkpoint["account_id"]
    path = raw_names.real(checkpoint["path"])      # `outcome` · `subdirs` 의 경로와 같은 꼴로 견준다

    if outcome.entries:
        # 이 폴더를 지금 다시 쟀다 - 위 폴더가 시간 초과로 끊기며 먼저 남긴 그 아래 줄은
        # 낡았다 (그사이 지워졌거나 이름이 바뀐 run 이 run 합계에만 남았다, 2026-12-08 실기).
        scan_store.drop_rows_under(conn, account_id, generation, path)
        scan_store.save_tree_entries(
            conn, account_id, generation, outcome.entries, path,
            details=getattr(outcome, "details", None), commit=False,
        )
    # 큰 파일은 시간 초과로 잘렸어도 이미 본 만큼은 쓸모가 있다. 완주 여부와
    # 무관하게 남긴다 - `entries` 와 같은 이유다.
    if outcome.largest_files:
        scan_store.save_large_files(conn, account_id, generation, outcome.largest_files,
                                    commit=False)
    if getattr(outcome, "largest_dirs", None):
        scan_store.save_large_dirs(conn, account_id, generation, outcome.largest_dirs,
                                   commit=False)
    # 검증 파일 (검증별 화면) - 큰 파일과 같다, 끊겼어도 본 만큼.
    if getattr(outcome, "verify_files", None):
        scan_store.save_verify_files(conn, account_id, generation, outcome.verify_files,
                                     commit=False)
    # 사람별 사용량 - 이 체크포인트가 측정 단위로 낸 것의 몫 (끊겼으면 끝난 하위 폴더의
    # 것만 - 남은 자식은 다시 재며 그때 더한다).
    owners = getattr(outcome, "owners", None)
    if owners:
        scan_store.add_owners(conn, account_id, generation, owners, owner_names, commit=False)
    # 합계에 들지 않은 곳. 이 폴더 아래 옛 줄은 위에서 걷었다 (`drop_rows_under`).
    if left:
        scan_store.left_rows.save(conn, account_id, generation, left, owner_names, folder=path,
                                  folder_kb=outcome.root_size_kb if outcome.completed else None, commit=False)

    if outcome.completed:
        scan_store.mark_done(
            conn,
            checkpoint["id"],
            size_kb=outcome.root_size_kb,
            error_message=outcome.error_message if outcome.partial else None,
        )
        return scan_store.STATUS_DONE

    if outcome.timed_out:
        # 아직 안 끝난 자식만 다시 큐에 넣는다. 이미 나온 것은 저장됐으므로
        # 다시 걷지 않는다 - 예전 방식과 갈리는 지점이다.
        remaining = _unmeasured(outcome, subdirs)
        if remaining:
            scan_store.mark_split(conn, checkpoint["id"], commit=False)
            scan_store.insert_children(conn, checkpoint, remaining)
            return scan_store.STATUS_SPLIT
        # 자식은 다 쟀는데 루트 줄이 안 나온 경우 - 합계는 자식들로 낼 수 있다.
        if outcome.entries:
            scan_store.mark_done(conn, checkpoint["id"], size_kb=outcome.root_size_kb)
            return scan_store.STATUS_DONE
        scan_store.mark_error(
            conn, checkpoint["id"],
            f"{timeout_seconds}초 내에 끝나지 않았고 하위 디렉터리도 없습니다",
        )
        return scan_store.STATUS_ERROR

    scan_store.mark_error(conn, checkpoint["id"], outcome.error_message or "알 수 없는 오류")
    return scan_store.STATUS_ERROR
