"""데이터 디렉터리 경로 결정 및 쓰기 안전성 점검.

읽기 전용 원칙(DESIGN.md 1부 1, 5절)의 핵심: 모니터링 대상 계정 경로에는 절대
쓰지 않고, 오직 사용자가 명시적으로 지정한 별도의 데이터 디렉터리에만 쓴다.
이 모듈이 그 "별도 디렉터리"를 어떻게 찾고 기억하는지를 담당한다.

우선순위:
1. 함수 인자로 명시된 경로 (예: `--data-dir` CLI 옵션)
2. `STORAGE_MANAGER_DATA_DIR` 환경 변수
3. 홈 디렉터리의 작은 포인터 파일 (`~/.storage_manager_vwp/data_dir`) —
   최초 실행 시 GUI에서 지정한 경로를 기억해 두는 용도.
4. 위 셋 다 없으면 None을 반환하고, 호출자가 최초 실행 안내를 하도록 한다.

포인터 파일을 배포 폴더가 아니라 홈 디렉터리에 두는 이유: 반입된 배포
디렉터리 자체는 배포 절차상 다시 덮어써질 수 있어 "매번 잊혀지지 않는 기억
장소"로 적합하지 않다.
"""

from __future__ import annotations

import logging
import os
import posixpath
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Mapping, Optional, Set

from . import answers

logger = logging.getLogger("smvwp.paths")


class DataDirError(Exception):
    """데이터 디렉터리를 확보/검증하지 못했을 때 발생."""


def pointer_dir(home: Optional[Path] = None) -> Path:
    home = home if home is not None else Path.home()
    return home / ".storage_manager_vwp"


def pointer_file(home: Optional[Path] = None) -> Path:
    return pointer_dir(home) / "data_dir"


def resolve_data_dir(
    explicit: Optional[str] = None,
    environ: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> Optional[Path]:
    """데이터 디렉터리를 우선순위에 따라 찾는다. 못 찾으면 None."""

    environ = environ if environ is not None else os.environ

    if explicit:
        return Path(explicit).expanduser().resolve()

    env_value = environ.get("STORAGE_MANAGER_DATA_DIR")
    if env_value:
        return Path(env_value).expanduser().resolve()

    candidate = pointer_file(home)
    if candidate.exists():
        try:
            text = candidate.read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        if text:
            return Path(text).expanduser()

    return None


def remember_data_dir(data_dir: Path, home: Optional[Path] = None) -> Path:
    """최초 지정한 데이터 디렉터리를 포인터 파일에 기억해 둔다."""

    target_dir = pointer_dir(home)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        pointer_file(home).write_text(str(data_dir), encoding="utf-8")
    except OSError as exc:
        raise DataDirError(f"포인터 파일을 쓸 수 없습니다: {target_dir}: {exc}") from exc
    return data_dir


def ensure_writable(data_dir: Path) -> None:
    """데이터 디렉터리가 생성 가능하고 실제로 쓰기 가능한지 확인한다.

    임시 파일을 하나 만들었다가 바로 지우는 방식으로 실제 쓰기 권한을 검증한다
    (디렉터리 존재만으로는 권한을 확신할 수 없기 때문).
    """

    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DataDirError(f"데이터 디렉터리를 만들 수 없습니다: {data_dir}: {exc}") from exc

    # 이름을 프로세스마다 다르게 만든다. 예전에는 하나로 고정해서, 두 프로세스가
    # 동시에 확인하면(cron 의 수집과 야간 스캔은 22:00 에 함께 뜬다) 먼저 지운 쪽
    # 때문에 늦은 쪽의 지우기가 "파일 없음" 으로 실패했고, 그것이 "쓸 수 없습니다"
    # 로 바뀌어 설정 읽기가 통째로 멈췄다 - 그 밤의 스캔이 시작되지 않았다.
    probe = data_dir / f".write_probe.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise DataDirError(f"데이터 디렉터리에 쓸 수 없습니다: {data_dir}: {exc}") from exc


@dataclass
class LocationInfo:
    """데이터 경로 후보 하나에 대한 판단 재료."""

    path: Path
    exists: bool
    writable: bool
    free_bytes: Optional[int]
    total_bytes: Optional[int]
    error: Optional[str] = None

    @property
    def usable(self) -> bool:
        return self.writable and self.error is None


def describe_location(path: Path) -> LocationInfo:
    """경로의 여유 공간과 쓰기 가능 여부를 조사한다 (실제로 쓰지는 않는다).

    아직 없는 경로면 만들 수 있는지를 가장 가까운 상위 디렉터리로 판단한다 -
    사용자가 `~/storage-manager-data`처럼 아직 없는 경로를 고르는 것이 정상
    흐름이기 때문."""

    probe_target = path
    while not probe_target.exists() and probe_target != probe_target.parent:
        probe_target = probe_target.parent

    free_bytes = total_bytes = None
    error = None
    try:
        usage = shutil.disk_usage(str(probe_target))
        free_bytes, total_bytes = usage.free, usage.total
    except OSError as exc:
        error = str(exc)

    writable = os.access(str(probe_target), os.W_OK) if probe_target.exists() else False

    return LocationInfo(
        path=path,
        exists=path.exists(),
        writable=writable,
        free_bytes=free_bytes,
        total_bytes=total_bytes,
        error=error,
    )


def suggest_data_dirs(home: Optional[Path] = None) -> List[LocationInfo]:
    """데이터 경로 후보를 여유 공간이 많은 순으로 제안한다.

    폐쇄망에서 관리자가 아니면 쓸 수 있는 곳이 몇 군데 없다. 시스템 경로를
    추측해 늘어놓기보다, 확실히 사용자 것인 위치만 제시하고 각각의 여유
    공간을 보여줘서 **사용자가 판단하게** 한다. 모니터링 대상 계정 내부는
    읽기 전용 원칙상 후보가 될 수 없으므로 아예 제안하지 않는다.
    """

    home = home if home is not None else Path.home()
    candidates = [home / "storage-manager-data"]

    # 환경변수로 이미 정해 뒀다면 그것을 첫 후보로 올린다.
    env_value = os.environ.get("STORAGE_MANAGER_DATA_DIR")
    if env_value:
        candidates.insert(0, Path(env_value).expanduser())

    seen = set()
    results: List[LocationInfo] = []
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        results.append(describe_location(candidate))
    return results


SCRIPT_SUFFIXES = (".sh", ".csh")


def restore_exec_bits(folder: Path) -> List[str]:
    """`folder` 의 스크립트(*.sh, *.csh)에 빠진 실행 권한을 되살리고 그 이름을 돌려준다.

    GitHub zip 에는 실려 있어도 들여오는 길이나 푸는 도구에서 빠지는 일이 있다 - 그때마다
    사람이 `chmod +x` 를 치지 않게. 읽을 수 있는 사람에게만 실행을 준다 (644 -> 755,
    600 -> 700). 이미 있으면 손대지 않고, 권한을 못 바꾸면(남의 파일) 조용히 넘어간다.
    윈도에는 이런 권한이 없다."""

    if os.name == "nt":
        return []
    fixed: List[str] = []
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return fixed
    for path in entries:
        if path.suffix not in SCRIPT_SUFFIXES:
            continue
        try:
            if not path.is_file() or os.access(path, os.X_OK):
                continue
            mode = path.stat().st_mode
            os.chmod(path, mode | ((mode & 0o444) >> 2))
        except OSError:
            continue
        fixed.append(path.name)
    return fixed


def format_bytes(size_bytes: Optional[int]) -> str:
    if size_bytes is None:
        return "-"
    value = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(value) < 1024 or unit == "PB":
            return f"{int(value):,} B" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024
    return f"{value:,.1f} PB"  # pragma: no cover


def assert_not_inside_monitored_paths(data_dir: Path, monitored_paths) -> None:
    """데이터 디렉터리가 모니터링 대상 계정 경로 내부(또는 그 자체)가 아님을
    확인한다. 읽기 전용 불변식을 설정 단계에서부터 강제하기 위한 안전망이다.

    계정의 저장소가 답하지 않으면 적힌 글자로 견준다 - 점검을 건너뛰지는 않는다 (예전에는 거기서 끝없이
    기다려, 볼륨 하나가 끊기면 설정을 읽는 창 · 수집 · 밤 스캔이 모두 멎었다)."""

    resolved_data_dir = data_dir.resolve()
    for raw_path in monitored_paths:
        try:
            monitored = _ask(str(raw_path), Path(raw_path).resolve)
        except answers.NoAnswer:
            monitored = Path(os.path.abspath(raw_path))
        except OSError:
            continue
        if resolved_data_dir == monitored or resolved_data_dir.is_relative_to(monitored):
            raise DataDirError(
                f"데이터 디렉터리({data_dir})가 모니터링 대상 경로({raw_path}) 내부에 "
                "있습니다. 반드시 분리된 경로를 사용하세요."
            )
        if monitored.is_relative_to(resolved_data_dir):
            raise DataDirError(
                f"모니터링 대상 경로({raw_path})가 데이터 디렉터리({data_dir}) 내부에 "
                "있습니다. 반드시 분리된 경로를 사용하세요."
            )


# -- 네트워크 파일시스템 감지 ----------------------------------------------
#
# ## 왜 이걸 봐야 하는가
#
# SQLite의 WAL 모드는 **네트워크 파일시스템에서 동작하지 않는다.** WAL은 여러
# 프로세스가 작은 공유 메모리(`-shm`)를 함께 보는 것을 전제로 하는데, 호스트가
# 다르면 메모리를 공유할 수 없기 때문이다 (SQLite 공식 문서). 게다가 NFS의
# `fcntl` 권고 잠금은 구현마다 어긋나기로 유명하다.
#
# 그 결과는 느려지는 것이 아니라 **DB가 깨지는 것**이고, 깨지면 그동안 쌓은
# 이력이 통째로 날아간다. 그래서 이 프로그램은 데이터 디렉터리가 네트워크
# 파일시스템 위에 있으면 WAL을 쓰지 않고 물러선다.
#
# ## 왜 마운트 지점을 직접 찾는가
#
# `statvfs`는 파일시스템 종류 이름을 주지 않는다. `df -T`를 부르면 외부 명령이
# 하나 더 늘고 로케일에 따라 출력이 달라진다. `/proc/mounts`는 커널이 주는
# 원본이라 가장 안정적이다 (`loadstat`이 `top` 대신 `/proc`을 읽는 것과 같은
# 이유다).

# 네트워크 파일시스템 종류. 여기 없는 종류는 로컬로 본다 - 모르는 것을
# 네트워크라고 단정해 WAL을 끄면, 멀쩡한 로컬 환경에서 이유 없이 느려진다.
NETWORK_FILESYSTEMS = frozenset({
    "nfs", "nfs4", "cifs", "smbfs", "smb3", "afs", "9p",
    "fuse.sshfs", "glusterfs", "lustre", "beegfs",
})

PROC_MOUNTS = Path("/proc/mounts")

# `/proc/mounts` 를 다시 읽기까지 (초) - `source` 를 주지 않은 것만 (시험은 파일을 준다).
#
# 창이 상세 스캔 현황을 그릴 때 볼륨을 세느라 계정마다 읽어, 화면이 1.6 · 2.4초 멈췄다
# (2026-12-07 실기 `[SM W-QBPW3-RVHBK]` - `paths._mount_entries` 의 read_text). 마운트가 많은
# 장비에서는 한 번 읽기도 짧지 않다. 마운트는 거의 바뀌지 않고, 바뀌어도 1분 안에 다시 본다.
# DB 를 열 때마다 묻는 저널 모드(`journal_mode_for`)도 같은 표를 읽는다.
MOUNTS_TTL_SECONDS = 60.0
_mounts_cache: Optional[tuple] = None   # (읽은 때 monotonic, 목록)
_mounts_lock = threading.Lock()


def _mount_entries(source: Optional[Path] = None) -> List["tuple"]:
    """`/proc/mounts`에서 (원본, 마운트 지점, 종류) 목록. 못 읽으면 빈 목록.

    원본은 NFS 라면 `ecfiler:/vol/cae` 같은 export 다. 이것이 **어느 볼륨인가**
    를 가르는 값이라, 스캔을 볼륨 단위로 나눌 때 쓴다. `source` 가 없으면 1분 동안
    읽은 것을 다시 쓴다 (`MOUNTS_TTL_SECONDS`)."""

    global _mounts_cache
    if source is not None:
        return _read_mounts(source)
    with _mounts_lock:
        cached = _mounts_cache
        now = time.monotonic()
        if cached is not None and 0 <= now - cached[0] < MOUNTS_TTL_SECONDS:
            return list(cached[1])
        entries = _read_mounts(PROC_MOUNTS)
        _mounts_cache = (now, tuple(entries))
        return entries


def _read_mounts(source: Path) -> List["tuple"]:
    try:
        raw = source.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    entries = []
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        # /proc/mounts는 공백 등을 8진 이스케이프로 적는다 (\040 = 공백).
        mount_point = parts[1].replace("\\040", " ")
        entries.append((parts[0], mount_point, parts[2]))
    return entries


# -- 답 없는 저장소 ----------------------------------------------------------
#
# 심링크를 풀려면 저장소에 물어야 한다. hard 마운트의 파일서버가 답이 없으면 그 물음은 돌아오지 않는다. 시작할
# 때 모든 계정의 경로를 묻는 자리(볼륨 나누기 · 설정 읽기)에서 볼륨 하나가 밤 전체를 세웠다 (2026-12-26 점검).
# 정한 만큼만 기다리고, 답 없던 자리는 한동안 다시 묻지 않고 적힌 글자로 본다.

RESOLVE_SECONDS = 5.0          # 경로 하나를 기다리는 한도
RESOLVE_TOTAL_SECONDS = 20.0   # 답 없는 것들에 이만큼 썼으면 그 뒤로는 하나에 `RESOLVE_QUICK_SECONDS` 만
RESOLVE_QUICK_SECONDS = 0.2
SILENT_TTL_SECONDS = 600.0     # 답 없던 자리를 다시 묻기까지
FOLLOWS_LINKS = os.name == "posix"
_silent: dict = {}             # 답 없던 자리 -> (그때 monotonic, 기다린 초)
_silent_lock = threading.Lock()


def forget_silent() -> None:
    """답 없던 자리들을 잊는다 (시험 · 사람이 다시 확인할 때)."""

    with _silent_lock:
        _silent.clear()


def _written_mount(text: str, entries: Iterable) -> "tuple":
    """적힌 글자로 본 마운트 `(지점, 종류)` - 저장소에 묻지 않는다. 모르면 `("", "")`."""

    best = ("", "")
    for _origin, mount_point, fs_type in entries:
        if _holds(mount_point, text) and len(mount_point) >= len(best[0]):
            best = (mount_point, fs_type)
    return best


def _ask(text: str, call: Callable, entries: Optional[Iterable] = None):
    """저장소에 묻는 `call()` 의 값 (예외도 그대로). 답이 없으면 `answers.NoAnswer`.

    적힌 경로가 NFS 마운트 위면 그 마운트를 함께 적어 둔다 - 같은 볼륨의 다른 계정도 답이 없다. `entries` 는
    부른 쪽이 이미 읽은 마운트 목록 (없으면 `/proc/mounts`)."""

    written = posixpath.normpath(text.replace("\\", "/"))
    point, fs_type = _written_mount(written, _mount_entries() if entries is None else entries)
    place = point if fs_type.lower() in NETWORK_FILESYSTEMS else written
    now = time.monotonic()
    with _silent_lock:
        for old in [name for name, (when, _seconds) in _silent.items() if now - when >= SILENT_TTL_SECONDS]:
            del _silent[old]
        if place in _silent:
            raise answers.NoAnswer(_silent[place][1], text)
        spent = sum(seconds for _when, seconds in _silent.values())
    limit = RESOLVE_SECONDS if spent < RESOLVE_TOTAL_SECONDS else RESOLVE_QUICK_SECONDS
    try:
        return answers.within(limit, call, text)
    except answers.NoAnswer:
        with _silent_lock:
            _silent[place] = (time.monotonic(), limit)
        logger.warning("저장소가 %.1f초 안에 답하지 않습니다 (%s) - %.0f분 동안 적힌 경로로 봅니다",
                       limit, place, SILENT_TTL_SECONDS / 60)
        raise


def _followed(path: Path, entries: Optional[Iterable] = None) -> "tuple":
    """`(마운트 지점과 견줄 표기, 저장소가 답했나)` - `_mount_comparable`."""

    text = str(path)
    answered = True
    if FOLLOWS_LINKS:
        try:
            text = _ask(text, lambda: os.path.realpath(text), entries)
        except answers.NoAnswer:
            answered = False
        except OSError:  # pragma: no cover - 방어적 처리
            pass
    return posixpath.normpath(text.replace("\\", "/")), answered


def _mount_comparable(path: Path, entries: Optional[Iterable] = None) -> str:
    """마운트 지점과 견줄 수 있는 표기로 바꾼다.

    **심링크는 반드시 풀어야 한다** - `/user/proj`가 NFS 마운트를 가리키는
    심링크면, 풀지 않고는 그 경로가 NFS 위라는 사실을 알 수 없다. 다만 그
    해석은 POSIX에서만 뜻이 있다 (`/proc/mounts`가 있는 곳). 개발 PC에서는
    `/user`가 `C:\\user`로 바뀌어 오히려 비교가 깨지므로 문자열만 다듬는다.
    저장소가 답하지 않으면 적힌 글자 그대로다 (`_ask`).
    """

    return _followed(path, entries)[0]


def filesystem_type(path: Path, source: Optional[Path] = None) -> Optional[str]:
    """이 경로가 올라가 있는 파일시스템 종류 (`nfs4`, `xfs` 등). 모르면 None.

    가장 긴 마운트 지점이 이긴다 - `/`와 `/user`가 둘 다 접두사면 `/user`가
    실제로 그 경로를 담고 있는 마운트다.

    여기만은 답을 끝까지 기다린다 - 데이터 디렉터리의 저널 모드(`journal_mode_for`)가 이것으로 정해진다.
    짐작으로 '로컬' 이라 하면 NFS 위의 DB 를 WAL 로 열어 깨뜨린다.
    """

    entries = _mount_entries(source)
    if not entries:
        return None

    target = str(path)
    if FOLLOWS_LINKS:
        try:
            target = os.path.realpath(target)
        except OSError:  # pragma: no cover - 방어적 처리
            pass
    target = posixpath.normpath(target.replace("\\", "/"))

    best_point = ""
    best_type = None
    for _origin, mount_point, fs_type in entries:
        if target == mount_point or target.startswith(mount_point.rstrip("/") + "/"):
            if len(mount_point) >= len(best_point):
                best_point, best_type = mount_point, fs_type
    return best_type


def is_network_filesystem(path: Path, source: Optional[Path] = None) -> bool:
    """이 경로가 네트워크 파일시스템 위인가.

    판단이 안 되면(리눅스가 아니거나 `/proc/mounts`를 못 읽으면) False를 준다 -
    모르는 상태에서 WAL을 끄면 개발 PC 같은 정상 환경이 이유 없이 느려진다.
    """

    fs_type = filesystem_type(path, source)
    return bool(fs_type) and fs_type.lower() in NETWORK_FILESYSTEMS


def journal_mode_for(path: Path, source: Optional[Path] = None) -> str:
    """이 경로에서 안전한 SQLite journal 모드.

    네트워크 파일시스템이면 `DELETE`(고전 롤백 저널)로 물러선다. 느리지만
    `-shm` 공유 메모리를 요구하지 않아, WAL처럼 조용히 깨지지 않는다.
    SQLite 문서가 네트워크 저장소에 권하는 방식이기도 하다.
    """

    return "DELETE" if is_network_filesystem(path, source) else "WAL"


# -- 볼륨 단위 묶기 ---------------------------------------------------------
#
# ## 왜 볼륨으로 묶는가
#
# 실측에서 갈렸다. **한 디렉터리를 여러 프로세스로 쪼개도 빨라지지 않는데**,
# 서로 다른 디렉터리 둘을 동시에 돌리면 처리량이 배가 됐다. 차이는 볼륨이다 -
# NetApp 은 볼륨 단위로 처리 능력이 갈리므로, 같은 볼륨 안에서 아무리 나눠도
# 그 볼륨의 한계를 넘지 못한다.
#
#   같은 볼륨 안에서 쪼개기 -> 안 늘어남 (동시 4개가 적정선)
#   다른 볼륨끼리 동시에    -> 배로 늘어남
#
# 그래서 "계정 N개를 동시에"가 아니라 **"볼륨마다 하나씩, 볼륨끼리 동시에"**가
# 맞는 단위다. 계정 둘이 같은 볼륨에 있으면 동시에 돌려 봐야 서로를 방해할 뿐이다.


def volume_key(path: Path, source: Optional[Path] = None) -> str:
    """이 경로가 올라탄 볼륨을 가리키는 값. 같은 값이면 같은 저장소다.

    NFS 면 export(`ecfiler:/vol/cae`)가, 로컬이면 장치가 된다. 판단이 안 되면
    마운트 지점을, 그것도 모르면 경로 자체를 준다 - **모를 때는 서로 다른
    볼륨으로 보는 편이 안전하다.** 같은 볼륨을 다른 것으로 오해하면 조금
    느려지는 정도지만, 다른 볼륨을 같다고 보면 병렬을 통째로 포기하게 된다.
    """

    entries = _mount_entries(source)
    if not entries:
        return str(path)

    target, answered = _followed(path, entries)
    best_point = best_type = ""
    best_origin = None
    for origin, mount_point, fs_type in entries:
        if target == mount_point or target.startswith(mount_point.rstrip("/") + "/"):
            if len(mount_point) >= len(best_point):
                best_point, best_origin, best_type = mount_point, origin, fs_type
    if not answered and best_type.lower() not in NETWORK_FILESYSTEMS:
        return str(path)     # 어디를 가리키는 심링크인지 듣지 못했다 - 로컬 디스크로 묶지 않는다
    return best_origin or best_point or str(path)


def _holds(outer: str, inner: str) -> bool:
    """`inner` 가 `outer` 이거나 그 아래인가 (문자열로 - 마운트 지점끼리)."""

    return inner == outer or inner.startswith(outer.rstrip("/") + "/")


def account_mount_points(account_paths: Iterable, source: Optional[Path] = None) -> Set[str]:
    """계정들이 올라탄 NFS 마운트 지점 - 계정을 품은 가장 깊은 마운트, 그리고 계정 아래에 따로 걸린 마운트.

    서버 부하 표본은 이것만 남기고 서버 부하 창도 이것만 읽는다 (2026-12-10 사용자 "서버 부하 이력에
    nfs 전 계정 마운트를 체크할 필요가 있나 - 53초 중 48초가 마운트 쪽, 해당 안 되는 계정까지 읽느라").
    서버에는 다른 사람 · 다른 과제의 automount 가 수십 · 수백 개 걸려 있다. 계정을 품은 마운트가 NFS 가
    아니면(로컬 · 아직 안 붙은 autofs) 그 계정 몫은 없다."""

    entries = _mount_entries(source)
    chosen: Set[str] = set()
    for path in account_paths:
        target = _mount_comparable(Path(str(path)), entries)
        best = None
        for _origin, mount_point, fs_type in entries:
            if _holds(mount_point, target):
                if best is None or len(mount_point) >= len(best[0]):
                    best = (mount_point, fs_type)
            elif fs_type.startswith("nfs") and _holds(target, mount_point):
                chosen.add(mount_point)
        if best is not None and best[1].startswith("nfs"):
            chosen.add(best[0])
    return chosen


def mounts_under(path: str, source: Optional[Path] = None) -> List[str]:
    """이 경로 **아래**에 따로 걸린 마운트 지점들 (스냅샷은 빼고). 스캔은 그 안도 걷지만 이 경로의 `df` 에는 안 들어간다
    - 잰 합계와 df 가 다른 까닭의 하나다 (`scan_overview.size_gap`). 표의 글자만 견주고 저장소에는 묻지 않는다."""

    from . import snapshots

    top = str(path or "").replace("\\", "/").rstrip("/")
    if not top:
        return []
    return sorted({mount_point for _origin, mount_point, _type in _mount_entries(source)
                   if mount_point.rstrip("/") != top and _holds(top, mount_point)
                   and not snapshots.in_snapshot(mount_point[len(top):])})


def group_by_volume(paths_by_key, source: Optional[Path] = None) -> "dict":
    """`{키: 경로}` 를 볼륨별로 묶는다 -> `{볼륨: [키, ...]}`.

    순서를 유지한다 (공정성 순환이 이미 정한 순서를 뒤집지 않기 위해).
    """

    grouped: "dict" = {}
    for key, path in paths_by_key:
        volume = volume_key(Path(path), source)
        grouped.setdefault(volume, []).append(key)
    return grouped
