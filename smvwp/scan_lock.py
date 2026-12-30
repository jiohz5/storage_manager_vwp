"""야간 상세 스캔의 실행 잠금 + 안전 중지(run ID 매칭) 요청.

DESIGN.md 1부 2-4 "안전한 중지, 강제 kill 없음" 원칙: 임의 PID에 signal을 보내지
않는다. 대신:

- 잠금 파일에 이번 실행의 run_id + pid를 적어 두고, 여러 야간 스캔이
  동시에(직렬 원칙 위반) 돌지 못하게 막는다. 잠금을 쥔 프로세스가 이미 죽어
  있으면(예: 강제 종료된 이전 실행) "죽은 잠금"으로 보고 회수한다 - 이때도
  그 PID에 아무 신호도 보내지 않고, 단순히 살아있는지만 확인한다
  (`os.kill(pid, 0)`은 신호 0번이라 실제로 아무 것도 죽이지 않는다).
- 중지 요청은 "이 run_id를 멈춰라"는 파일만 남긴다. 스캐너는 매 작업 단위
  전에 이 파일이 자신의 run_id와 일치하는지 확인하고, 일치하면 체크포인트를
  남긴 채로 스스로 멈춘다. 잘못된 PID를 죽일 위험이 원천적으로 없다.

## 다른 장비

데이터 디렉터리는 NFS 에 있어 여러 장비가 함께 본다 (창은 로그인할 때마다 다른
장비에 뜰 수 있고, cron 은 setup_cron 을 돌린 장비에 있다). pid 는 그 장비
안에서만 뜻이 있으므로 잠금에 **장비 이름**을 함께 적는다.

- 같은 장비의 잠금은 pid 로 살아 있는지 본다. 그 번호가 살아 있어도 잠금 파일의 시각이
  `REUSED_PID_SECONDS` 넘게 멈춰 있으면 죽은 것으로 본다 - 장비가 꺼졌다 켜진 뒤 다른 프로그램이 그
  번호를 받은 것이다. 예전에는 그 프로그램이 끝날 때까지 밤마다 '이미 실행 중' 이었다 (2026-12-26).
- 다른 장비의 잠금은 pid 로 알 수 없다. 쥔 쪽이 `HEARTBEAT_SECONDS` 마다 잠금
  파일의 시각을 갱신하므로, 그것이 `FOREIGN_STALE_SECONDS` 넘게 멈춰 있으면 죽은
  것으로 본다. 예전에는 다른 장비의 pid 를 이 장비에서 찾아(당연히 없으니) 죽은
  잠금으로 보고 가져갔다 - 두 장비에서 스캔이 겹쳐 돌았다.
- 쥔 쪽은 갱신할 때마다 잠금이 아직 자기 것인지 본다(`touch`). 잃었으면(지워졌거나
  남이 가져갔으면) 스스로 멈춘다. 알아채는 것은 갱신 주기 안이고, 걷던 폴더는 몇 초
  안에 접는다 (중지 요청과 같다 - 강제로 끊지 않고 끝난 하위 폴더는 남긴다,
  `walker.STOP_CHECK_SECONDS`). `du` 엔진이면 재던 디렉터리를 마저 끝낸 뒤라 겹쳐 도는
  시간이 체크포인트 하나만큼(최대 `detail_task_timeout_seconds`)일 수 있다.
  그동안 같은 디렉터리를 둘이 재도 결과는 경로마다 한 줄로 덮어써지므로 망가지지
  않는다 - 파일서버 일을 한 번 더 할 뿐이다.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import atomic


class LockError(Exception):
    pass


class LockBusyError(LockError):
    """다른(살아있는) 프로세스가 이미 야간 스캔 잠금을 쥐고 있음."""


def lock_file(data_dir: Path) -> Path:
    return data_dir / "nightly_scan.lock"


def stop_request_file(data_dir: Path) -> Path:
    return data_dir / "nightly_scan_stop.json"


# 쥔 쪽이 잠금 파일 시각을 갱신하는 주기, 그리고 다른 장비의 잠금을 죽은 것으로
# 볼 때까지 기다리는 시간. 갱신은 따로 도는 스레드가 하므로 체크포인트가 길어도
# 밀리지 않는다 - 10분은 장비 사이 시계 차이까지 넉넉히 덮는다.
HEARTBEAT_SECONDS = 60
FOREIGN_STALE_SECONDS = 10 * 60
# 같은 장비의 pid 가 살아 있는데 이만큼 갱신이 없으면 다른 프로그램이 받은 번호다. 밤 실행이 기다리는
# 시간(20분, `nightly_scan.DEFAULT_LOCK_WAIT_SECONDS`)보다 짧게 - 22시에 막 켜진 장비도 그 밤을 시작한다.
REUSED_PID_SECONDS = 15 * 60


def this_host() -> str:
    return socket.gethostname()


def _version() -> str:
    from . import __version__

    return __version__


@dataclass
class LockInfo:
    run_id: str
    pid: int
    triggered_by: str
    started_at: str
    # 예전 잠금 파일에는 없다 - 없으면 이 장비의 것으로 본다.
    host: str = ""
    # 쥔 프로세스의 판과 앱 폴더 (2026-12-08) - `setup_cron` 이 "옛 판으로 돌고 있다" 를
    # 알아보려고. 예전 잠금 파일에는 없다 (그것 자체가 옛 판이라는 뜻이다).
    version: str = ""
    app_dir: str = ""

    @property
    def on_this_host(self) -> bool:
        return not self.host or self.host == this_host()


def _pid_alive(pid: int) -> bool:
    """pid가 살아 있는지만 확인한다 (신호 0번 - 실제로 아무 것도 죽이지 않음).

    테스트에서는 이 함수를 그대로 몽키패치해서 플랫폼에 상관없이 동작을
    검증한다 (Windows 개발 PC에서는 POSIX와 signal 0 처리 방식이 달라서).
    """

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # 존재는 하지만 신호 보낼 권한이 없음 -> 살아있는 것으로 취급
    except OSError:
        return False
    return True


def _read_json(path: Path) -> Optional[dict]:
    """그 파일의 JSON 객체 - 없거나, 못 읽거나(NFS 가 잠깐 삐끗해도), 깨졌으면 None. 예외를 내지 않는다."""

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def read_lock(data_dir: Path) -> Optional[LockInfo]:
    """잠금의 내용. 없어도 None, 못 읽어도 None 이다 - 정말 없는지는 `is_gone`."""

    raw = _read_json(lock_file(data_dir))
    if raw is None:
        return None
    try:
        # 아는 항목만 읽는다. 모르는 항목 하나 때문에 잠금을 '없음' 으로 읽으면
        # 살아 있는 잠금을 가져가게 된다.
        return LockInfo(**{key: raw[key] for key in LockInfo.__dataclass_fields__ if key in raw})
    except TypeError:
        return None


def is_gone(data_dir: Path) -> bool:
    """잠금 파일이 정말 없나. 잠깐 못 본 것(NFS)은 없는 것이 아니다."""

    try:
        os.stat(str(lock_file(data_dir)))
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def is_mine(info: LockInfo) -> bool:
    """이 프로세스가 쥔 잠금인가."""

    return info.on_this_host and info.pid == os.getpid()


def _server_now(data_dir: Path) -> float:
    """파일서버의 지금 - 새로 만든 파일의 시각. 못 만들면(읽기만 되는 사람) 이 장비의 시계."""

    probe = data_dir / f"nightly_scan.clock.{this_host()}.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(probe, "w", encoding="utf-8"):
            pass
        return os.stat(str(probe)).st_mtime
    except OSError:
        return time.time()
    finally:
        try:
            os.unlink(str(probe))
        except OSError:
            pass


def _quiet_too_long(data_dir: Path, limit: float) -> bool:
    """쥔 쪽이 `limit` 초 넘게 잠금 파일의 시각을 갱신하지 않았나. 못 보면 아니라고 한다.

    시각은 파일서버가 적는다. 이 장비의 시계와 어긋나 있으면 살아 있는 잠금도 낡아 보이므로, 낡아 보일 때만
    파일서버의 시계로 다시 잰다."""

    try:
        written = os.stat(str(lock_file(data_dir))).st_mtime
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return time.time() - written >= limit and _server_now(data_dir) - written >= limit


def _holder_alive(data_dir: Path, info: LockInfo) -> bool:
    if info.on_this_host:
        return _pid_alive(info.pid) and not _quiet_too_long(data_dir, REUSED_PID_SECONDS)
    return not _quiet_too_long(data_dir, FOREIGN_STALE_SECONDS)


def is_locked(data_dir: Path) -> bool:
    """살아있는 프로세스가 쥔 유효한 잠금이 있는지."""

    info = read_lock(data_dir)
    if info is None:
        return False
    return _holder_alive(data_dir, info)


def running_here(data_dir: Path) -> Optional[LockInfo]:
    """**이 장비에서** 지금 도는 스캔의 잠금. 없거나, 죽었거나, 다른 장비의 스캔이면 None.

    수집기가 그 스캔의 CPU 를 '우리' 로 세려고 묻는다 (`servermon.ServerMonitor`) - 다른 장비의 스캔은 이 장비의 CPU 를
    쓰지 않는다."""

    info = read_lock(data_dir)
    if info is None or not info.on_this_host or not _holder_alive(data_dir, info):
        return None
    return info


def touch(data_dir: Path, run_id: str) -> bool:
    """이 run_id 가 쥔 잠금이면 시각을 갱신하고 True. 잃었으면 False.

    잃었다는 것은 잠금 파일이 없거나 다른 run_id 가 적혀 있다는 뜻이다. 읽다가
    잠깐 실패한 것(NFS)은 잃은 것으로 치지 않는다 - 그것으로 스캔을 멈추면 안 된다."""

    path = lock_file(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    if not isinstance(raw, dict):
        return True
    if raw.get("run_id") != run_id:
        return False
    try:
        os.utime(str(path), None)
    except OSError:
        pass   # 갱신을 못 해도 잠금은 여전히 우리 것이다
    return True


def _file_age(path: Path) -> Optional[float]:
    """잠금 파일을 마지막으로 쓴 뒤 몇 초 - 없으면 None, stat 도 못 하면 0 (방금 쓴 것으로 친다)."""

    try:
        return max(0.0, time.time() - path.stat().st_mtime)
    except FileNotFoundError:
        return None
    except OSError:
        return 0.0


def acquire_lock(data_dir: Path, triggered_by: str) -> str:
    """야간 스캔 잠금을 얻는다. 성공하면 새 run_id를 반환한다.

    이미 살아있는 프로세스가 잠금을 쥐고 있으면 LockBusyError. 죽은
    프로세스가 남긴 잠금이면 조용히 회수한다 (자기 자신을 대체).
    """

    path = lock_file(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    # **`O_EXCL` 로 만든다.** 예전에는 "읽어 보고 없으면 쓴다" 였는데, 그 사이가
    # 비어 있다 - cron 이 22:00:00 에 뜨는 순간 사람이 GUI 에서 버튼을 누르면
    # 둘 다 "없음"을 읽고 둘 다 써서, 둘 다 자기가 잠금을 쥔 줄 알고 돈다.
    #
    # NFS 위에서도 안전하다. NFSv3 의 EXCLUSIVE create 는 verifier 로 원자성을
    # 보장한다 - 이 프로그램의 데이터 디렉터리가 NFS 라 그 점이 중요하다.
    for attempt in (0, 1):
        info = LockInfo(
            run_id=uuid.uuid4().hex,
            pid=os.getpid(),
            triggered_by=triggered_by,
            started_at=datetime.now(timezone.utc).isoformat(),
            host=this_host(),
            version=_version(),
            app_dir=str(Path(__file__).resolve().parent.parent),
        )
        try:
            handle = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            existing = read_lock(data_dir)
            if existing is not None and _holder_alive(data_dir, existing):
                raise LockBusyError(
                    f"이미 실행 중인 야간 스캔이 있습니다 "
                    f"(run_id={existing.run_id}, pid={existing.pid}, "
                    f"장비={existing.host or this_host()})"
                )
            if existing is None:
                # 있는데 못 읽었다 - 남이 방금 만들어 아직 내용을 쓰는 중이거나(O_EXCL 로 만든 뒤
                # 쓰기 전), NFS 가 잠깐 못 읽었다. 예전에는 이것도 '죽은 잠금' 으로 보고 지워
                # 살아 있는 잠금을 가져갔다 (2026-12-13 검토). 쥔 쪽은 `HEARTBEAT_SECONDS` 마다
                # 시각을 갱신하므로, 다른 장비의 잠금처럼 `FOREIGN_STALE_SECONDS` 넘게 그대로일
                # 때만 죽은 것(쓰다 죽어 깨진 파일)으로 본다.
                age = _file_age(path)
                if age is None:
                    if attempt == 0:
                        continue    # 그사이 남이 지웠다 - 다시 만들어 본다
                    raise LockBusyError("잠금 파일이 생겼다 없어졌습니다 - 잠시 뒤 다시 해 보세요")
                if age < FOREIGN_STALE_SECONDS:
                    raise LockBusyError(
                        f"잠금 파일을 읽지 못했습니다 ({age:.0f}초 전에 쓰임 - 막 만들어졌거나 잠깐 "
                        f"못 읽음). 잠시 뒤 다시 해 보세요"
                    )
            # 죽은 프로세스가 남긴 잠금이다. 지우고 딱 한 번 더 해 본다 - 그
            # 사이에 다른 실행이 먼저 쥐었다면 위에서 LockBusyError 가 난다.
            if attempt == 0:
                try:
                    os.unlink(str(path))
                except OSError:  # pragma: no cover - 남이 먼저 지웠을 뿐
                    pass
                continue
            raise LockBusyError("잠금 파일을 회수하지 못했습니다")

        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(asdict(info), stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            # 다 못 쓴 잠금 (디스크가 참 등) - 남겨 두면 낡을 때까지 아무도, 우리도 시작하지 못한다
            held = read_lock(data_dir)
            if held is None or held.run_id == info.run_id:
                try:
                    os.unlink(str(path))
                except OSError:
                    pass
            raise
        return info.run_id

    raise LockBusyError("잠금을 얻지 못했습니다")  # pragma: no cover - 위에서 끝난다


# 잠금 파일을 지우려다 "남이 쓰는 중" 이면 다시 해 보는 횟수와 간격.
#
# 윈도는 남이 열고 있는 파일을 지우지 못한다 (WinError 32). 잠금을 기다리는 쪽은
# 짧은 간격으로 잠금 파일을 읽으므로, 푸는 순간이 그 읽기와 겹치면 지우기가 실패해
# 잠금이 남았다. 리눅스(NFS 포함)는 열린 파일도 지운다 - 실기에서는 첫 번에 된다.
RELEASE_TRIES = 5
RELEASE_RETRY_SECONDS = 0.05


def release_lock(data_dir: Path, run_id: str) -> None:
    """이 run_id가 쥔 잠금일 때만 지운다 (그 사이 다른 실행이 잠금을 새로
    얻었다면 건드리지 않는다 - 남의 잠금을 실수로 지우지 않기 위한 안전망)."""

    info = read_lock(data_dir)
    if info is None or info.run_id != run_id:
        return
    for attempt in range(RELEASE_TRIES):
        try:
            lock_file(data_dir).unlink()
            return
        except FileNotFoundError:
            return
        except OSError:      # 윈도의 PermissionError, NFS 의 잠깐
            if attempt == RELEASE_TRIES - 1:
                raise
            time.sleep(RELEASE_RETRY_SECONDS)


def request_stop(data_dir: Path, run_id: str, by: str = "") -> None:
    """안전 중지 요청. `by` 는 어디서 했나 (`scan_store.runs.STOP_*` - `setup_cron` 이 다음 번에 '내가 멈춘 것이
    다시 안 떴다' 를 알아보고, 멈춘 실행이 그 줄에 누가 멈췄는지 남긴다). 파일은 다음 실행이 시작할 때 지운다."""

    body = {"run_id": run_id, "requested_at": datetime.now(timezone.utc).isoformat(),
            "user": _user(), "host": this_host()}
    if by:
        body["by"] = by
    atomic.write_json(stop_request_file(data_dir), body)


def _user() -> str:
    import getpass

    try:
        return getpass.getuser()
    except Exception:   # 계정 이름을 모르는 환경 (컨테이너 등)
        return ""


def read_stop_request(data_dir: Path) -> Optional[dict]:
    """남아 있는 안전 중지 요청 - 다음 실행이 아직 시작하지 않았다는 뜻이다. 없으면 None."""

    raw = _read_json(stop_request_file(data_dir))
    return raw if raw is not None and raw.get("run_id") else None


def is_stop_requested(data_dir: Path, run_id: str) -> bool:
    """이 실행을 멈추라 했나. 못 읽었으면 아니라고 한다 - 몇 초 뒤 다시 묻는다. 도는 동안 갈래마다 1초에 한 번
    묻는 것이라, 예외를 내면 파일서버가 한 번 삐끗한 것으로 그 계정이 끝난다 (2026-12-26)."""

    raw = _read_json(stop_request_file(data_dir))
    return raw is not None and raw.get("run_id") == run_id


def clear_stop_request(data_dir: Path) -> None:
    """지난 요청을 지운다. 못 지워도 그만이다 - 요청은 그 실행 번호에만 듣는다."""

    try:
        stop_request_file(data_dir).unlink()
    except OSError:
        pass
