"""창(GUI)의 오류 기록을 파일로 남기고, 처리되지 않은 예외에 창이 꺼지지 않게 한다.

cron 으로 도는 수집과 야간 스캔은 출력이 이미 `logs/*_cron.log` 로 간다
(`setup_cron.csh`). 창은 그렇지 않았다 - 표준 오류가 run.csh 를 띄운 터미널로만
나가서, 터미널을 닫으면 무엇이 잘못됐는지 남는 것이 없었다. 폐쇄망 장비에서는
그 기록이 원인을 짚을 거의 유일한 단서다.

- **문제만** 남긴다 (WARNING 이상). 정상 동작은 남기지 않는다.
- **크기에 상한이 있다** (`MAX_BYTES` x `BACKUP_COUNT + 1`). 데이터 디렉터리가 이
  기록으로 불어나면 안 된다.
- **호스트마다 따로** 쓴다. 데이터 디렉터리는 NFS 에 있어 여러 장비가 함께 쓰는데,
  NFS 에서는 여러 장비가 한 파일 끝에 덧붙이는 것이 안전하지 않다.
- 터미널에도 지금처럼 찍는다.

## 세그폴트 (`catch_crashes`, 2026-12-16)

파이썬 예외는 위 기록에 남지만, Qt 안에서 프로세스가 통째로 죽으면 (`Segmentation fault
(core dumped)`) 아무것도 남지 않았다 - 실기에서 '진단' 을 누르자 창이 그렇게 꺼졌고, 어디서
죽었는지는 짐작뿐이었다. 이제 그때 모든 스레드의 파이썬 스택을 `logs/crash-<호스트>.log` 에
남기고 (`faulthandler`), 다음에 창을 띄울 때 죽은 자리를 경고 한 줄로 알린다 - 오류 보고
코드(`[SM W-…]`)에 그 자리가 다섯 글자로 붙어 `fb` 가 푼다.
"""

from __future__ import annotations

import faulthandler
import logging
import logging.handlers
import os
import re
import socket
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

MAX_BYTES = 1_000_000
BACKUP_COUNT = 2
FORMAT = "%(asctime)s %(levelname)s %(name)s [%(threadName)s] %(message)s"

logger = logging.getLogger(__name__)


def gui_log_path(data_dir: Path) -> Path:
    host = socket.gethostname().split(".")[0] or "host"
    return data_dir / "logs" / f"gui-{host}.log"


def log_to_file(path: Path) -> Optional[logging.Handler]:
    """루트 로거에 파일 기록을 붙인다. 같은 파일이면 두 번 붙이지 않는다.

    기록할 곳을 못 만들면 None - 기록을 못 남기는 것이 창을 막으면 안 된다.
    파일은 처음 남길 것이 생길 때 만든다 (`delay`) - 문제가 없으면 빈 파일도 없다."""

    root = logging.getLogger()
    target = str(path.absolute())
    for handler in root.handlers:
        if getattr(handler, "baseFilename", None) == target:
            return handler
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("오류 기록 위치를 만들지 못했습니다: %s", path.parent, exc_info=True)
        return None
    handler = logging.handlers.RotatingFileHandler(
        target, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8", delay=True,
        errors="backslashreplace",      # UTF-8 이 아닌 이름이 든 줄도 남는다 (`raw_names`)
    )
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter(FORMAT))
    root.addHandler(handler)
    if not any(type(h) is logging.StreamHandler or getattr(h, "_smvwp_feedback", False)
               for h in root.handlers):
        # 루트에 처리기가 하나라도 생기면 파이썬이 대신 찍어 주던 것이 멈춘다.
        # 터미널에서 띄운 사람은 지금처럼 보이게 둔다. 피드백 코드(`feedback`)가 켜져
        # 있으면 그것이 터미널에 찍으니 또 붙이지 않는다 (같은 말이 두 번 나온다).
        stream = logging.StreamHandler()
        stream.setLevel(logging.WARNING)
        stream.setFormatter(logging.Formatter(FORMAT))
        root.addHandler(stream)
    return handler


def keep_running_on_errors() -> None:
    """처리되지 않은 예외를 남기고, 창은 그대로 둔다.

    PyQt5 는 슬롯에서 처리되지 않은 예외가 나면 traceback 을 찍고 qFatal 로 앱을
    끝낸다 - 창 안에서 스캔이 돌고 있었다면 그것도 함께 멈춘다. 앱이 예외 처리
    함수를 걸어 두면 끝내지 않고 그 함수에 맡긴다. 여기서는 남기기만 한다."""

    uncaught = logging.getLogger("smvwp.uncaught")

    def hook(kind, value, traceback) -> None:
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, traceback)
            return
        uncaught.critical("처리되지 않은 예외", exc_info=(kind, value, traceback))

    def thread_hook(args) -> None:
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread is not None else "?"
        uncaught.critical(
            "작업 스레드의 처리되지 않은 예외 (%s)", name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = hook
    threading.excepthook = thread_hook


# ---------------------------------------------------------------------------
# 세그폴트 - 죽은 자리 남기기
# ---------------------------------------------------------------------------

# 창을 띄울 때 맨 앞에 적는 줄 - 그 뒤에 `Fatal Python error` 가 오면 그 창이 죽은 것이다.
CRASH_START = "# 창 시작 "
CRASH_MARKS = ("Fatal Python error: ", "Windows fatal exception: ")
# 알린 기록은 이 이름으로 옮겨 둔다 (지난 한 번만) - '진단' 창이 다시 보여 준다.
CRASH_SEEN_SUFFIX = ".1"
# 죽지 않고 쌓인 '창 시작' 줄이 이만큼 넘으면 비우고 새로 쓴다.
CRASH_KEEP_BYTES = 64_000
# 알림 줄에 싣는 우리 코드 자리 수 (안쪽부터).
CRASH_FRAMES = 3
# 진단 창 · 알림이 쓰는 말머리 (`smvwp_cli.py diagnose` 가 찾는다).
CRASH_PREFIX = "지난번 창이 비정상으로 끝났습니다 "

_FRAME = re.compile(r'^\s*File "(?P<path>.+)", line (?P<line>\d+) in (?P<func>.+?)\s*$')
_THREAD = re.compile(r"^(?P<current>Current thread|Thread) (?P<ident>0x[0-9a-fA-F]+)")

# 죽을 때 faulthandler 가 쓸 파일 - 프로세스가 끝날 때까지 열어 둔다.
_crash_stream = None
# 그 파일의 자리 (`catch_crashes` 가 정한다) - '진단' 창이 지난번 것을 찾는다.
_crash_log: Optional[Path] = None


def crash_log_path(log_dir: Path) -> Path:
    host = socket.gethostname().split(".")[0] or "host"
    return Path(log_dir) / "logs" / f"crash-{host}.log"


@dataclass
class Crash:
    """죽은 한 번 - 까닭(`Segmentation fault`), 그 창이 뜬 때 · 판, 죽은 스레드의 우리 코드 자리."""

    reason: str
    started: str = ""
    version: str = ""
    # (앱 폴더 기준 경로, 줄, 함수) - 안쪽부터
    frames: List[Tuple[str, int, str]] = field(default_factory=list)
    # 죽은 스레드가 우리 코드 밖(Qt 안쪽 · 표준 라이브러리)만이었으면 그 맨 안쪽 한 줄
    outside: str = ""

    def where(self) -> str:
        if self.frames:
            return " < ".join(f"{Path(path).name}:{line} {func}"
                              for path, line, func in self.frames[:CRASH_FRAMES])
        return self.outside or "(자리 모름)"

    def text(self) -> str:
        when = " · ".join(part for part in (self.started, f"판 {self.version}" if self.version else "")
                          if part)
        return f"{self.reason}{f' ({when})' if when else ''} - {self.where()}"


def _rel(path: str) -> Optional[str]:
    """죽은 판의 경로에서 앱 폴더 기준 경로 (`smvwp/gui/main_window.py`) - 우리 것이 아니면 None.

    앱 폴더를 옮겨 풀었어도 (새 ZIP) 같은 파일을 가리키도록 `smvwp/` 부터 자른다."""

    norm = path.replace("\\", "/")
    if norm.endswith("/smvwp_cli.py") or norm == "smvwp_cli.py":
        return "smvwp_cli.py"
    at = norm.rfind("/smvwp/")
    if at >= 0:
        return norm[at + 1:]
    return norm if norm.startswith("smvwp/") else None


def read_crash(text: str) -> Optional[Crash]:
    """crash 기록 글에서 마지막으로 죽은 한 번. 죽은 적이 없으면 None."""

    at, mark = max((text.rfind(mark), mark) for mark in CRASH_MARKS)
    if at < 0:
        return None
    before, after = text[:at], text[at + len(mark):]
    lines = after.splitlines()
    crash = Crash(reason=lines[0].strip() if lines else "?")
    start = before.rfind(CRASH_START)
    if start >= 0:
        head = before[start + len(CRASH_START):].splitlines()[0]
        parts = head.split(" 판 ", 1)
        crash.started = parts[0].strip()
        if len(parts) > 1:
            crash.version = parts[1].split()[0]
    # 죽은 스레드는 'Current thread' 묶음 (없으면 맨 처음 묶음)
    blocks: List[Tuple[bool, List[Tuple[str, int, str]]]] = []
    for line in lines[1:]:
        head = _THREAD.match(line)
        if head:
            blocks.append((head.group("current") == "Current thread", []))
            continue
        frame = _FRAME.match(line)
        if frame and blocks:
            blocks[-1][1].append((frame.group("path"), int(frame.group("line")), frame.group("func")))
    chosen = next((frames for current, frames in blocks if current), blocks[0][1] if blocks else [])
    for path, line, func in chosen:
        rel = _rel(path)
        if rel is not None:
            crash.frames.append((rel, line, func))
    if not crash.frames and chosen:
        path, line, func = chosen[0]
        crash.outside = f"{path.replace(chr(92), '/').rsplit('/', 1)[-1]}:{line} {func}"
    return crash


def crash_log() -> Optional[Path]:
    """이 프로세스가 죽으면 스택을 남길 파일 - 켜지 않았으면 None."""

    return _crash_log


def last_seen_crash(log_dir: Optional[Path] = None) -> Optional[Crash]:
    """지난번에 알린 죽음 (옮겨 둔 `crash-<호스트>.log.1`) - '진단' 창이 한 줄로 보여 준다.

    `log_dir` 를 안 주면 이 프로세스가 켠 기록 옆 (`catch_crashes`)."""

    path = crash_log_path(log_dir) if log_dir is not None else _crash_log
    if path is None:
        return None
    seen = path.with_name(path.name + CRASH_SEEN_SUFFIX)
    try:
        return read_crash(seen.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


def catch_crashes(log_dir: Path, version: str = "", enable: Callable = faulthandler.enable,
                  now: Optional[float] = None) -> Optional[Crash]:
    """죽을 때 모든 스레드의 파이썬 스택을 `logs/crash-<호스트>.log` 에 (`faulthandler`).

    지난번 창이 거기에 죽은 자리를 남겼으면 경고 한 줄로 알리고 (오류 보고에 센다) 기록을
    `.1` 로 옮긴다 - 그 죽음을 돌려준다. 기록을 못 남겨도 창은 뜬다 (None)."""

    global _crash_stream, _crash_log
    path = crash_log_path(log_dir)
    _crash_log = path
    crash = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            crash = read_crash(path.read_text(encoding="utf-8", errors="replace"))
            if crash is not None or path.stat().st_size > CRASH_KEEP_BYTES:
                os.replace(path, path.with_name(path.name + CRASH_SEEN_SUFFIX))
        stream = open(path, "a", encoding="utf-8")
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        stream.write(f"{CRASH_START}{stamp} 판 {version} pid {os.getpid()}\n")
        stream.flush()
        enable(file=stream, all_threads=True)
    except (OSError, ValueError, RuntimeError):
        logger.warning("비정상 종료 기록을 켜지 못했습니다: %s", path, exc_info=True)
        return crash
    previous, _crash_stream = _crash_stream, stream
    if previous is not None:
        try:
            previous.close()
        except OSError:  # pragma: no cover
            pass
    if crash is not None:
        from . import feedback

        here = feedback.APP_ROOT
        logger.warning("%s%s", CRASH_PREFIX, crash.text(),
                       extra={feedback.SITES_KEY: [(here / rel, line) for rel, line, _ in crash.frames[:2]]})
    return crash


def stop_catching(disable: Callable = faulthandler.disable) -> None:
    """기록을 끄고 파일을 닫는다 (시험 · 창을 다시 띄울 때). 창이 끝날 때는 부르지 않아도 된다."""

    global _crash_stream, _crash_log
    stream, _crash_stream, _crash_log = _crash_stream, None, None
    if stream is None:
        return
    disable()
    try:
        stream.close()
    except OSError:  # pragma: no cover
        pass
