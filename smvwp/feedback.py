"""피드백 코드 - 폐쇄망 터미널의 경고·오류를 몇 글자로 돌려받는다 (2026-12).

사내 장비의 로그는 밖으로 꺼낼 수 없다. 사람이 화면을 보고 손으로 칠 수 있는 것은 몇
글자뿐이라, 터미널에 찍는 경고·오류 줄마다 꼬리표를 단다::

    [SM V1204.2] storage manager gui 시작 ...        (판 - 맨 처음 한 번)
    05:41 [SM W-K3P9Q-3-31.2] 스캔 DB 가 잠겨 있어 서버 부하 표본을 미뤄 둡니다 ...
    05:42 [SM E-7HD2A-M3PZ1-QX4RB-OE] 서버 부하 표본 저장 실패
    [SM Z-w3-e1] 끝 - 경고 3 · 오류 1                (끝날 때)

대괄호 안만 쳐 보내면 된다. 개발 쪽은 `smvwp_cli.py fb <코드>` 로 (판이 다르면
`--rev <커밋>` 으로 그 판의 소스에서) 어느 파일 몇째 줄인지 되짚는다.

- 첫 글자: V 시작(판), I 알림(창이 뜨기까지 걸린 시간), W 경고, E 오류, Z 끝.
- 다섯 글자: 그 줄을 남긴 자리(앱 폴더 기준 `파일:줄`)의 crc32 를 크록퍼드 base32 로.
  O/0, I/L/1 을 헷갈려 쳐도, 소문자로 쳐도 같게 읽는다. 파이썬 `hash` 는 프로세스마다
  달라 쓰지 않는다.
- 예외면 다섯 글자가 둘 더: 우리 코드에서 예외가 난 마지막 자리와 그것을 부른 자리. 그리고
  예외 종류의 머리글자 (OperationalError -> OE).
- 끝의 숫자: 그 말에 든 숫자(몇 초·몇 벌) 앞의 셋.

**켜 둔다 - 사용자가 그만하라 할 때까지** (`ENABLED_BY_DEFAULT`). 사람마다 끄려면
`setenv SMVWP_FEEDBACK 0`, 평소 줄(INFO)까지 보려면 `setenv SMVWP_FEEDBACK all`.
켜져 있으면 창 기록(`applog`)은 터미널에 따로 찍지 않는다 - 같은 말이 두 번 나오지 않게
(파일에는 traceback 까지 그대로 남는다).

창은 이것과 따로 `FeedbackLog` 를 붙인다 (`attach_log`): 같은 줄을
`<데이터>/logs/feedback-<호스트>.log` 에 쌓고, 옆 메뉴 '오류 보고' 의 빨간 숫자가 그 줄 수다.
"""

from __future__ import annotations

import atexit
import builtins
import logging
import logging.handlers
import os
import re
import socket
import subprocess
import sys
import threading
import time
import zlib
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, TextIO, Tuple

from . import __version__

# 사용자가 그만하라 할 때까지 켠다 (2026-12-05). 끌 때는 이것을 False 로.
ENABLED_BY_DEFAULT = True
ENV = "SMVWP_FEEDBACK"

# 크록퍼드 base32 - 헷갈리는 I L O U 가 없다.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_LOOKALIKE = str.maketrans({"O": "0", "I": "1", "L": "1", "U": "V"})

APP_ROOT = Path(__file__).resolve().parent.parent

# 같은 자리의 같은 말은 이 사이에 한 번만 (창의 작업자는 5초마다 같은 경고를 낼 수 있다).
REPEAT_SECONDS = 60.0
MESSAGE_CHARS = 110
MAX_NUMBERS = 3
# 경고가 아니어도 기본으로 보이는 알림 - 창이 뜨기까지 걸린 시간 (`stall_watch`).
INFO_LOGGERS = ("smvwp.gui.stall_watch",)

# 눈에 띄게 (2026-12-05 요청 - '아, 이 줄을 넘겨 줘야겠구나' 가 바로 보이게). 표시는 모두
# KS X 1001 에 있는 글자라 EUC-KR 터미널에서도 보인다. 색은 터미널일 때만 (cron 로그 X).
MARKS = {"W": "▶", "E": "▶", "I": "▷"}
COLORS = {"W": "\x1b[30;43m", "E": "\x1b[1;37;41m", "I": "\x1b[1m"}
RESET = "\x1b[0m"
HINT = "      ▲ 이 [SM …] 대괄호 안을 Claude 에게 넘겨 주세요 - 끝날 때 한 줄로 모아 다시 보여 줍니다"
RULE = "━" * 64
HAND_OVER_TITLE = "★ Claude 에게 넘겨 주세요 ★  아래 ▶▶ ◀◀ 사이 한 줄만 그대로 옮기면 됩니다"
# 끝 줄에 모으는 코드 가짓수 - 넘치면 `+N` (그것들은 위쪽 줄에 있다).
HAND_OVER_LIMIT = 6


# ---------------------------------------------------------------------------
# 코드 만들기
# ---------------------------------------------------------------------------

def normalize(code: str) -> str:
    return code.strip().upper().translate(_LOOKALIKE)


def site_code(rel: str, line: int) -> str:
    """`파일:줄` 의 다섯 글자 지문 (25비트)."""

    value = zlib.crc32(f"{rel}:{line}".encode("utf-8")) & 0x1FFFFFF
    chars = []
    for _ in range(5):
        chars.append(ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def rel_path(path) -> str:
    """앱 폴더 기준 경로 (`smvwp/cycle.py`). 앱 밖의 파일은 이름만."""

    try:
        return Path(os.path.realpath(str(path))).relative_to(APP_ROOT).as_posix()
    except (ValueError, OSError):
        return Path(str(path)).name


def _ours(filename: str) -> bool:
    try:
        Path(os.path.realpath(filename)).relative_to(APP_ROOT)
        return True
    except (ValueError, OSError):
        return False


def type_code(kind) -> str:
    name = getattr(kind, "__name__", str(kind))
    capitals = "".join(ch for ch in name if ch.isupper())
    return capitals or name[:2].upper()


def _numbers(record: logging.LogRecord) -> List[str]:
    args = record.args
    if isinstance(args, Mapping):
        values = list(args.values())
    elif isinstance(args, tuple):
        values = list(args)
    else:
        values = []
    out = []
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            out.append(str(value))
        elif isinstance(value, float):
            out.append(f"{value:.1f}")
        if len(out) >= MAX_NUMBERS:
            break
    return out


def _level_letter(record: logging.LogRecord) -> str:
    if record.levelno >= logging.ERROR:
        return "E"
    if record.levelno >= logging.WARNING:
        return "W"
    return "I"


# 기록이 `extra` 로 대 주는 자리 `[(파일 경로, 줄), ...]` - 남긴 줄 바로 뒤에 다섯 글자로 붙는다.
# 화면 멈춤은 남긴 줄이 늘 `stall_watch` 라, 멈춘 자리를 이것으로 단다 (`fb` 가 푼다).
SITES_KEY = "smvwp_sites"


def code_for(record: logging.LogRecord, with_numbers: bool = True) -> str:
    parts = [_level_letter(record), site_code(rel_path(record.pathname), record.lineno)]
    for path, line in getattr(record, SITES_KEY, None) or ():
        parts.append(site_code(rel_path(path), line))
    if record.exc_info and record.exc_info[0] is not None:
        kind, _value, tb = record.exc_info
        frames: List[Tuple[str, int]] = []
        while tb is not None:
            frames.append((tb.tb_frame.f_code.co_filename, tb.tb_lineno))
            tb = tb.tb_next
        ours = [frame for frame in frames if _ours(frame[0])]
        for filename, lineno in reversed(ours[-2:]):
            parts.append(site_code(rel_path(filename), lineno))
        parts.append(type_code(kind))
    if with_numbers:
        parts += _numbers(record)
    return "-".join(parts)


def exception_code(exc: BaseException) -> str:
    """예외 하나의 코드 `E-XXXXX-YYYYY-OE` - 우리 코드에서 난 마지막 자리 · 그것을 부른 자리 · 종류.

    로그 줄 없이 화면에 까닭과 함께 보일 때 (`nightly_scan` 이 밤 기록에 남긴다). `fb` 가 같은 길로 푼다."""

    frames: List[Tuple[str, int]] = []
    tb = exc.__traceback__
    while tb is not None:
        frames.append((tb.tb_frame.f_code.co_filename, tb.tb_lineno))
        tb = tb.tb_next
    ours = [frame for frame in frames if _ours(frame[0])]
    parts = ["E"] + [site_code(rel_path(filename), lineno) for filename, lineno in reversed(ours[-2:])]
    parts.append(type_code(type(exc)))
    return "-".join(parts)


def exception_places(exc: BaseException) -> List[Tuple[str, int, str]]:
    """예외가 난 우리 코드 자리 `[(파일, 줄, 함수), ...]` - 난 자리부터, 부른 자리 둘까지."""

    frames = []
    tb = exc.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        if _ours(code.co_filename):
            frames.append((rel_path(code.co_filename), tb.tb_lineno, code.co_name))
        tb = tb.tb_next
    return list(reversed(frames[-3:]))


def exception_place(exc: BaseException) -> str:
    """`[V1223.2 smvwp/a.py:91 함수 < smvwp/b.py:12 함수]` - 밤 기록에 (둘까지)."""

    places = exception_places(exc)[:2]
    if not places:
        return ""
    return f"[V{version_code()} " + " < ".join(f"{rel}:{line} {name}" for rel, line, name in places) + "]"


def _long_message(record: logging.LogRecord) -> str:
    try:
        text = record.getMessage()
    except Exception:  # pragma: no cover - 형식이 틀린 기록
        text = str(record.msg)
    text = " ".join(text.split())
    if len(text) > DETAIL_MESSAGE_CHARS:
        text = text[: DETAIL_MESSAGE_CHARS - 1] + "…"
    return text


def _message(record: logging.LogRecord) -> str:
    try:
        text = record.getMessage()
    except Exception:  # pragma: no cover - 형식이 틀린 기록
        text = str(record.msg)
    text = " ".join(text.split())
    if len(text) > MESSAGE_CHARS:
        text = text[: MESSAGE_CHARS - 1] + "…"
    return text


# ---------------------------------------------------------------------------
# 터미널로
# ---------------------------------------------------------------------------

class FeedbackHandler(logging.Handler):
    """경고·오류를 `시각 [SM 코드] 말` 한 줄로 터미널에. 같은 자리의 되풀이는 눌러 둔다."""

    _smvwp_feedback = True

    def __init__(self, stream: Optional[TextIO] = None,
                 clock: Callable[[], float] = time.monotonic,
                 level: int = logging.WARNING, info_loggers=INFO_LOGGERS,
                 interactive: Optional[bool] = None, color: Optional[bool] = None):
        super().__init__(logging.DEBUG)
        self._stream = stream
        self._clock = clock
        self.threshold = level
        self._info_loggers = tuple(info_loggers)
        # 사람이 보는 터미널인가 (안내 줄) · 색을 입히나. None 이면 찍을 때 스트림을 보고.
        self.interactive = interactive
        self.color = color
        self.counts = {"W": 0, "E": 0}
        self._seen: Dict[str, None] = {}      # 나온 경고·오류 코드 (숫자 뺀 것), 나온 순서
        self._hinted = False
        self._last: Dict[str, float] = {}
        self._held: Dict[str, int] = {}
        self._mutex = threading.Lock()

    def stream(self) -> TextIO:
        return self._stream or sys.stderr

    def is_interactive(self) -> bool:
        return self.interactive if self.interactive is not None else _isatty(self.stream())

    def is_colored(self) -> bool:
        return self.color if self.color is not None else color_wanted(self.stream())

    def seen_codes(self) -> List[str]:
        with self._mutex:
            return list(self._seen)

    def wanted(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        if record.levelno < logging.INFO:
            return False
        return self.threshold <= logging.INFO or record.name.startswith(self._info_loggers)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if not self.wanted(record):
                return
            letter = _level_letter(record)
            key = code_for(record, with_numbers=False)
            now = self._clock()
            with self._mutex:
                if letter in self.counts:
                    self.counts[letter] += 1
                    self._seen.setdefault(key, None)
                last = self._last.get(key)
                if last is not None and now - last < REPEAT_SECONDS:
                    self._held[key] = self._held.get(key, 0) + 1
                    return
                self._last[key] = now
                held = self._held.pop(key, 0)
                hint = letter in self.counts and not self._hinted and self.is_interactive()
                if hint:
                    self._hinted = True
            stamp = datetime.fromtimestamp(record.created).strftime("%H:%M")
            tag = f"{MARKS[letter]} [SM {code_for(record)}]"
            if self.is_colored():
                tag = f"{COLORS[letter]}{tag}{RESET}"
            lines = [f"{stamp} {tag} {_message(record)}" + (f" (+{held})" if held else "")]
            if hint:
                lines.append(HINT)
            _write(self.stream(), "\n".join(lines) + "\n")
        except Exception:  # pragma: no cover - 찍다 실패해도 프로그램은 계속
            self.handleError(record)


def _write(stream: TextIO, text: str) -> None:
    """표시 글자를 못 내는 터미널(ascii 등)에서도 줄은 나가게 - 못 내는 글자만 `?`."""

    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(encoding, "replace").decode(encoding))
    stream.flush()


def color_wanted(stream, env: Optional[Mapping[str, str]] = None) -> bool:
    """색을 입혀도 되나 - 터미널이고, NO_COLOR 가 없고, TERM 이 dumb 이 아닐 때."""

    env = os.environ if env is None else env
    if "NO_COLOR" in env or env.get("TERM", "") in ("", "dumb"):
        return False
    return _isatty(stream)


def version_code(version: str = __version__) -> str:
    """`2026.12.04.2` -> `1204.2` (해는 뺀다 - 칠 글자를 줄인다)."""

    parts = version.split(".")
    if len(parts) >= 3:
        return f"{parts[1]}{parts[2]}.{parts[3] if len(parts) > 3 else '0'}"
    return version


def banner_line(command: str = "") -> str:
    host = socket.gethostname().split(".")[0]
    python = ".".join(str(part) for part in sys.version_info[:2])
    what = f" {command}" if command else ""
    return (f"[SM V{version_code()}] storage manager{what} · 파이썬 {python} · {host} - "
            f"경고·오류는 ▶ [SM …] 로 찍힙니다. 그 안을 Claude 에게 넘겨 주세요 "
            f"(끄기: setenv {ENV} 0)")


def summary_line(handler: FeedbackHandler) -> str:
    return f"[SM Z-w{handler.counts['W']}-e{handler.counts['E']}]"


def hand_over_text(handler: FeedbackHandler) -> str:
    """그 실행에서 나온 코드를 한 줄로 - `SM V1205.2 W-K3P9Q E-…-OE Z-w3-e1`.

    숫자는 뺀다 (칠 글자를 줄인다 - 숫자가 궁금하면 위쪽 줄에 있다)."""

    codes = handler.seen_codes()
    parts = [f"V{version_code()}"] + codes[:HAND_OVER_LIMIT]
    if len(codes) > HAND_OVER_LIMIT:
        parts.append(f"+{len(codes) - HAND_OVER_LIMIT}")
    parts.append(f"Z-w{handler.counts['W']}-e{handler.counts['E']}")
    return "SM " + " ".join(parts)


def hand_over_lines(handler: FeedbackHandler, color: bool = False) -> List[str]:
    """끝날 때 찍는 것. 경고·오류가 없었으면 조용히 한 줄, 있었으면 눈에 띄는 띠."""

    if not handler.seen_codes():
        return [summary_line(handler)]
    middle = f"  ▶▶  {hand_over_text(handler)}  ◀◀"
    if color:
        middle = f"{COLORS['W']}{middle}{RESET}"
    return [RULE, HAND_OVER_TITLE, middle, RULE]


# ---------------------------------------------------------------------------
# 창의 오류 보고 - 파일에 쌓고 옆 메뉴에 센다 (2026-12-05)
# ---------------------------------------------------------------------------

# 느린 것(화면 멈춤·홈 읽기)을 따로 세게 - 남기는 쪽이 `extra={SLOW_KEY: True}` 로 표시한다.
SLOW_KEY = "smvwp_slow"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 2
# 창이 들고 있는 최근 줄 (파일에는 모두).
KEEP_ENTRIES = 200
# '자세히 복사' 에 싣는 말 길이 - 한 줄 복사 · 파일 줄의 것(`MESSAGE_CHARS`)보다 길게.
DETAIL_MESSAGE_CHARS = 500


def log_path(data_dir: Path) -> Path:
    """`<데이터>/logs/feedback-<호스트>.log` - 창 기록(`applog`)처럼 호스트마다 따로.

    NFS 에서는 여러 장비가 한 파일 끝에 덧붙이는 것이 안전하지 않다."""

    host = socket.gethostname().split(".")[0] or "host"
    return Path(data_dir) / "logs" / f"feedback-{host}.log"


def _detail_of(record: logging.LogRecord, letter: str) -> dict:
    """기록 하나를 사람이 읽을 조각으로 - 다섯 글자 코드로 줄이기 전에 (`error_report.window_items`)."""

    exc = record.exc_info[1] if record.exc_info else None
    places = exception_places(exc) if exc is not None else []
    own = (rel_path(record.pathname), record.lineno, record.funcName or "")
    for path, line in getattr(record, SITES_KEY, None) or ():
        places.append((rel_path(path), line, ""))
    if own not in places:
        places.append(own)
    return {"level": letter, "message": _long_message(record), "places": places,
            "kind": type(exc).__name__ if exc is not None else "",
            "text": str(exc) if exc is not None else "", "slow": bool(getattr(record, SLOW_KEY, False))}


class FeedbackLog(logging.Handler):
    """창에서 난 경고·오류를 세고 `[SM 코드]` 줄로 파일에 쌓는다.

    터미널 줄(`FeedbackHandler`)과 같은 코드·같은 되풀이 규칙이다 - 같은 자리는 1분에 한
    번만 적고 `reported` 에 센다 (5초마다 같은 경고가 옆 메뉴 숫자를 부풀리지 않게).
    `counts` 는 되풀이까지 센다 (끝 줄 `Z-w3-e1` 과 같은 뜻). 파일을 못 쓰더라도 세기는
    계속한다. 줄이 새로 생기면 `add_listener` 로 건 함수를 부른다 - 기록을 남긴 스레드에서."""

    def __init__(self, path: Optional[Path], clock: Callable[[], float] = time.monotonic):
        super().__init__(logging.WARNING)
        self.path = Path(path) if path is not None else None
        self._clock = clock
        self.counts = {"W": 0, "E": 0}
        self.reported = 0
        self.slow = 0
        self.started = time.time()
        # (시각, 코드 - 숫자까지, 말 - `DETAIL_MESSAGE_CHARS` 까지) - '자세히 복사' 가 쓴다
        self.entries: List[Tuple[float, str, str]] = []
        # 코드(숫자 뺀 것)마다 [몇 번 - 되풀이까지, 처음 시각, 마지막 시각]
        self.tally: Dict[str, list] = {}
        # 코드마다 마지막 것의 자리 · 종류 · 글 - 오류 보고 창의 설명 (`error_report`)
        self.details: Dict[str, dict] = {}
        self._seen: Dict[str, None] = {}
        self._last: Dict[str, float] = {}
        self._held: Dict[str, int] = {}
        self._listeners: List[Callable[[], None]] = []
        self._mutex = threading.Lock()
        self._file: Optional[logging.Handler] = None
        self._headed = False

    def seen_codes(self) -> List[str]:
        with self._mutex:
            return list(self._seen)

    def add_listener(self, listener: Callable[[], None]) -> None:
        with self._mutex:
            self._listeners.append(listener)

    def remove_listener(self, listener: Callable[[], None]) -> None:
        with self._mutex:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno < logging.WARNING:
            return
        try:
            letter = _level_letter(record)
            key = code_for(record, with_numbers=False)
            now = self._clock()
            with self._mutex:
                self.counts[letter] += 1
                self._seen.setdefault(key, None)
                tally = self.tally.setdefault(key, [0, record.created, record.created])
                tally[0] += 1
                tally[2] = record.created
                self.details[key] = _detail_of(record, letter)
                last = self._last.get(key)
                if last is not None and now - last < REPEAT_SECONDS:
                    self._held[key] = self._held.get(key, 0) + 1
                    return
                self._last[key] = now
                held = self._held.pop(key, 0)
                self.reported += 1
                if getattr(record, SLOW_KEY, False):
                    self.slow += 1
                code = code_for(record)
                message = _message(record) + (f" (+{held})" if held else "")
                self.entries.append((record.created, code, _long_message(record)
                                     + (f" (+{held})" if held else "")))
                del self.entries[:-KEEP_ENTRIES]
                listeners = list(self._listeners)
                head = not self._headed
                self._headed = True
            stamp = datetime.fromtimestamp(record.created).strftime("%Y-%m-%d %H:%M:%S")
            lines = []
            if head:
                lines.append(f"{stamp} {banner_line('gui')}")
            lines.append(f"{stamp} {MARKS[letter]} [SM {code}] {message}")
            self._write_lines(lines)
            for listener in listeners:
                listener()
        except Exception:  # pragma: no cover - 남기다 실패해도 창은 계속
            self.handleError(record)

    def _write_lines(self, lines: List[str]) -> None:
        if self.path is None:
            return
        try:
            if self._file is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                handler = logging.handlers.RotatingFileHandler(
                    str(self.path), maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT,
                    encoding="utf-8", delay=True, errors="backslashreplace")
                handler.setFormatter(logging.Formatter("%(message)s"))
                self._file = handler
            for line in lines:
                self._file.handle(logging.makeLogRecord({"msg": line, "levelno": logging.WARNING}))
        except OSError:
            # 파일을 못 쓰는 것이 창을 막으면 안 된다 - 세기는 계속 (`reported`).
            self.path = None
            self.handleError(logging.makeLogRecord({"msg": "feedback log"}))

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
        super().close()


def detail_lines(log: FeedbackLog, line: str = "",
                 sections: Sequence[Tuple[str, Sequence[str]]] = ()) -> List[str]:
    """오류 보고의 '자세히 복사' (2026-12-16) - 한 줄(`hand_over_text`)은 숫자를 떼고 여섯 가지에서 자른다.
    여기는 코드마다 몇 번 · 처음 · 마지막, 숫자까지 붙은 줄 (최근 `KEEP_ENTRIES`, 시각 · 말 그대로), 이 창에서
    띠로 남긴 코드 (부하 시험), 그리고 부르는 쪽이 덧붙이는 절 (`sections` - 부하 안전장치 기록)."""

    host = socket.gethostname().split(".")[0]
    with log._mutex:
        entries = list(log.entries)
        tally = {key: list(value) for key, value in log.tally.items()}
        counts = dict(log.counts)
        slow = log.slow
        started = log.started

    def stamp(moment: float, full: bool = True) -> str:
        return datetime.fromtimestamp(moment).strftime("%m-%d %H:%M:%S" if full else "%H:%M:%S")

    out = [f"SM V{version_code()} 자세히 · {host} · 창 연 때 {stamp(started)} · 오류 {counts.get('E', 0)}"
           f" · 경고 {counts.get('W', 0)} · 느림 {slow}"]
    if line:
        out.append(f"한 줄: {line}")
    if tally:
        out.append("== 코드마다 (몇 번 - 되풀이까지 · 처음 ~ 마지막)")
        for key, (count, first, last) in sorted(tally.items(), key=lambda item: item[1][1]):
            out.append(f"{key} x{count} · {stamp(first)} ~ {stamp(last, full=False)}")
    if entries:
        out.append(f"== 줄 (최근 {KEEP_ENTRIES}까지 - 숫자 · 말 그대로)")
        out += [f"{stamp(moment)} {code} {message}" for moment, code, message in entries]
    for title, lines in noted_codes():
        out.append(f"== {title}")
        out += list(lines)
    for title, lines in sections:
        if lines:
            out.append(f"== {title}")
            out += list(lines)
    return out


_LOG: Optional[FeedbackLog] = None


def attach_log(path: Optional[Path]) -> FeedbackLog:
    """루트 로거에 오류 보고 기록을 붙인다 (한 번만 - 두 번째는 붙인 것을 돌려준다)."""

    global _LOG
    root = logging.getLogger()
    if _LOG is not None and _LOG in root.handlers:
        return _LOG
    _LOG = FeedbackLog(path)
    root.addHandler(_LOG)
    return _LOG


def attached_log() -> Optional[FeedbackLog]:
    return _LOG if _LOG is not None and _LOG in logging.getLogger().handlers else None


def detach_log() -> None:
    """시험용 - 붙인 것을 뗀다."""

    global _LOG
    if _LOG is not None:
        logging.getLogger().removeHandler(_LOG)
        _LOG.close()
    _LOG = None


_INSTALLED: Optional[FeedbackHandler] = None


def _mode(env: Mapping[str, str]) -> Optional[int]:
    value = (env.get(ENV) or "").strip().lower()
    if value in ("0", "off", "no", "false"):
        return None
    if value in ("all", "info", "debug"):
        return logging.INFO
    if value in ("1", "on", "yes", "true"):
        return logging.WARNING
    return logging.WARNING if ENABLED_BY_DEFAULT else None


def _isatty(stream) -> bool:
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _goodbye() -> None:
    handler = _INSTALLED
    if handler is None:
        return
    try:
        lines = hand_over_lines(handler, handler.is_colored())
        for title, codes in noted_codes():
            lines += band(title, codes, handler.is_colored())
        _write(handler.stream(), "\n".join(lines) + "\n")
    except Exception:  # pragma: no cover - 끝나는 길
        pass


def say_goodbye() -> None:
    """끝 줄을 지금 - `os._exit` 로 나가는 길은 `atexit` 를 지나지 않는다 (`smvwp_cli._leave_now`)."""

    if _INSTALLED is not None and _INSTALLED.interactive:
        _goodbye()


# ---------------------------------------------------------------------------
# 몇 줄짜리 코드 - 부하 시험 `SM T…` (2026-12-09 "이걸 피드백 코드로도 남겨 줘")
# ---------------------------------------------------------------------------

# 경고 한 줄의 꼬리표와 달리 칸이 많아 따로 띠로 찍는다. 끝날 때 한 번 더 (최근 몇 개).
NOTED_KEEP = 4
_NOTED: List[Tuple[str, List[str]]] = []
_NOTED_LOCK = threading.Lock()


def band(title: str, lines: Sequence[str], color: bool = False) -> List[str]:
    """`▶▶ … ◀◀` 띠 - 끝 줄의 '넘겨 주세요' 와 같은 모양."""

    out = [RULE, title]
    for line in lines:
        middle = f"  ▶▶  {line}  ◀◀"
        out.append(f"{COLORS['W']}{middle}{RESET}" if color else middle)
    out.append(RULE)
    return out


def note_codes(title: str, lines: Sequence[str]) -> None:
    """터미널에 띠로 찍고 오류 보고 파일(`feedback-<호스트>.log`)에도 남긴다. 끝날 때 다시 보인다."""

    lines = [line for line in lines if line]
    if not lines:
        return
    with _NOTED_LOCK:
        _NOTED.append((title, list(lines)))
        del _NOTED[:-NOTED_KEEP]
    handler = _INSTALLED
    if handler is not None and handler in logging.getLogger().handlers:
        try:
            _write(handler.stream(), "\n".join(band(title, lines, handler.is_colored())) + "\n")
        except Exception:  # pragma: no cover - 찍다 실패해도 계속
            pass
    log = attached_log()
    if log is not None:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log._write_lines([f"{stamp} {MARKS['I']} {title}"] + [f"{stamp}   {line}" for line in lines])


def noted_codes() -> List[Tuple[str, List[str]]]:
    with _NOTED_LOCK:
        return [(title, list(lines)) for title, lines in _NOTED]


def forget_noted() -> None:
    """시험용."""

    with _NOTED_LOCK:
        _NOTED.clear()


def install(command: str = "", env: Optional[Mapping[str, str]] = None,
            stream: Optional[TextIO] = None, tty: Optional[bool] = None) -> Optional[FeedbackHandler]:
    """루트 로거에 붙인다 (한 번만). 꺼져 있으면 None.

    판 줄과 끝 줄은 사람이 보는 터미널일 때만 - cron 은 15분마다 로그 파일에 두 줄씩
    쌓을 이유가 없다. 경고·오류 줄은 어디서든 (cron 로그에서도 같은 코드로 찾는다)."""

    global _INSTALLED
    level = _mode(os.environ if env is None else env)
    if level is None:
        return None
    root = logging.getLogger()
    if _INSTALLED is not None and _INSTALLED in root.handlers:
        return _INSTALLED
    target = stream or sys.stderr
    interactive = tty if tty is not None else _isatty(target)
    handler = FeedbackHandler(stream, level=level, interactive=interactive,
                              color=interactive and color_wanted(target, os.environ if env is None else env))
    root.addHandler(handler)
    if level <= logging.INFO:
        if root.level == logging.NOTSET or root.level > logging.INFO:
            root.setLevel(logging.INFO)
    else:
        # 평소에는 이 알림만 - 루트를 INFO 로 내리면 모든 info 호출이 기록을 만든다.
        for name in INFO_LOGGERS:
            chosen = logging.getLogger(name)
            if chosen.level == logging.NOTSET or chosen.level > logging.INFO:
                chosen.setLevel(logging.INFO)
    _INSTALLED = handler
    if interactive:
        _write(target, banner_line(command) + "\n")
        atexit.register(_goodbye)
    return handler


def uninstall() -> None:
    """시험용 - 붙인 것을 뗀다."""

    global _INSTALLED
    if _INSTALLED is not None:
        logging.getLogger().removeHandler(_INSTALLED)
    atexit.unregister(_goodbye)
    _INSTALLED = None


def active() -> bool:
    return _INSTALLED is not None and _INSTALLED in logging.getLogger().handlers


def shows(record: logging.LogRecord) -> bool:
    """이 기록을 피드백 줄이 터미널에 찍나 - 다른 터미널 처리기가 같은 말을 또 찍지 않게."""

    return active() and _INSTALLED.wanted(record)


# ---------------------------------------------------------------------------
# 되짚기 (개발 쪽) - `smvwp_cli.py fb`
# ---------------------------------------------------------------------------

def _source_names(root: Path) -> List[Path]:
    found = list(root.glob("*.py")) + list((root / "smvwp").rglob("*.py")) + list((root / "tests").glob("*.py"))
    return sorted(path for path in found if "__pycache__" not in path.parts)


def working_tree_sources(root: Optional[Path] = None) -> Dict[str, List[str]]:
    root = root or APP_ROOT
    return {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8", errors="replace").splitlines()
            for path in _source_names(root)}


def git_sources(rev: str, root: Optional[Path] = None) -> Dict[str, List[str]]:
    """다른 판의 소스 - 코드를 보낸 장비의 판이 지금 소스와 다를 때."""

    root = root or APP_ROOT
    names = subprocess.run(["git", "ls-tree", "-r", "--name-only", rev], cwd=str(root),
                           capture_output=True, text=True, check=True).stdout.split()
    files = {}
    for name in names:
        if not name.endswith(".py") or not (name.count("/") == 0 or name.startswith(("smvwp/", "tests/"))):
            continue
        text = subprocess.run(["git", "show", f"{rev}:{name}"], cwd=str(root), capture_output=True,
                              check=True).stdout.decode("utf-8", errors="replace")
        files[name] = text.splitlines()
    return files


VERSION_FILE = "smvwp/__init__.py"


def version_in(text: str) -> Optional[str]:
    """보낸 글에 든 판 코드 (`V1204.2` -> `1204.2`, 진단 코드 `D1206.6` 도). 없으면 None."""

    match = re.search(r"(?<![A-Za-z0-9])[VD](\d{4})\.(\d+)(?![\d.])", text, re.IGNORECASE)
    return f"{match.group(1)}.{match.group(2)}" if match else None


def commit_for_version(code: str, root: Optional[Path] = None) -> Optional[str]:
    """판 코드(`1204.2`)가 처음 들어간 커밋 - 그 장비가 받은 zip 의 소스.

    해는 코드에 없으니 가장 최근 해의 것. git 이 없거나 기록이 얕으면(얕은 clone) None."""

    root = root or APP_ROOT
    needle = f'.{code[:2]}.{code[2:4]}.{code.split(".", 1)[1]}"'

    def git(*args) -> str:
        return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=True, timeout=60).stdout

    try:
        hashes = git("log", "--format=%H", "-S", needle, "--", VERSION_FILE).split()
        for commit in hashes:
            if needle in git("show", f"{commit}:{VERSION_FILE}"):
                return commit
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _known_types() -> Dict[str, List[str]]:
    import sqlite3

    found: Dict[str, List[str]] = {}
    kinds = [value for value in vars(builtins).values()
             if isinstance(value, type) and issubclass(value, BaseException)]
    kinds += [sqlite3.OperationalError, sqlite3.DatabaseError, sqlite3.IntegrityError,
              subprocess.TimeoutExpired, subprocess.CalledProcessError]
    for kind in kinds:
        found.setdefault(type_code(kind), []).append(kind.__name__)
    return found


_KIND_NAMES = {"V": "시작 (판)", "I": "알림", "W": "경고", "E": "오류", "Z": "끝"}


def _site_index(sources: Mapping[str, List[str]]) -> Dict[str, List[Tuple[str, int, str]]]:
    index: Dict[str, List[Tuple[str, int, str]]] = {}
    for rel, lines in sources.items():
        for number, source in enumerate(lines, 1):
            index.setdefault(site_code(rel, number), []).append((rel, number, source.strip()))
    return index


def _places(token: str, index: Mapping[str, List[Tuple[str, int, str]]]) -> List[str]:
    places = index.get(normalize(token), [])
    if not places:
        return [f"  {normalize(token)} -> 이 소스에서 못 찾음 (보낸 장비의 판이 다르면 --rev <커밋>)"]
    return [f"  {normalize(token)} -> {rel}:{number}: {source[:120]}" for rel, number, source in places]


def decode(text: str, sources: Mapping[str, List[str]]) -> List[str]:
    """사람이 쳐 보낸 글을 한 줄씩 풀어 말한다. `SM` 마다 나눠 - 진단 코드(`SM D…`,
    `field_check.decode_code`) · 부하 시험 코드(`SM T…`, `loadtest.decode_code`)와 경고 코드를
    한 번에 보내도 된다."""

    from . import field_check, loadtest, search_bench

    index = _site_index(sources)
    out: List[str] = []
    for segment in re.split(r"(?<![A-Za-z0-9])(?=\[?SM(?![A-Za-z0-9]))", text, flags=re.IGNORECASE):
        if not segment.strip():
            continue
        if search_bench.is_code(segment):
            out += search_bench.decode_code(segment.replace("[", " ").replace("]", " "))
        elif loadtest.is_code(segment):
            # 단계 줄만 따로 와도 다른 줄의 사양(H) · 코어(A)로 '서버 전체의 몇 %' 를 말하게
            out += loadtest.decode_code(segment, cpus=loadtest.cpus_in(text))
        elif field_check.is_code(segment):
            out += field_check.decode_code(segment, lambda token: _places(token, index))
        else:
            out += _decode_feedback(segment, index)
    return out


# 오류 보고 한 줄 끝의 부하 안전장치 (`loadguard.code_token`) - `Gd<멈춤>-<낮춤>-<가장 낮게>` 낮, `Gn…` 밤 · 주말.
# 글자 없는 `G…` 는 둘을 섞어 세던 판 (.29.4 까지).
_GUARD = re.compile(r"(?<![A-Za-z0-9])G([dDnN]?)(\d+)-(\d+)-(\d+[xX]\d+|[xX])(?![A-Za-z0-9])")
_GUARD_WHEN = {"d": "낮 스캔", "n": "밤 · 주말 스캔", "": "낮 · 밤 안 가림"}


# 그 뒤의 읽은 빠르기 (`read_speed.code_token`) - `R<세기>-<기대의 몇 %, 가운데>-<가장 느린 계정>`, 견줄 시험이 없으면 `-x`.
_SPEED = re.compile(r"(?<![A-Za-z0-9])R(\d+[xX]\d+|[xX])-(?:(\d+)-(\d+)|[xX])(?![A-Za-z0-9])")


def _decode_feedback(text: str, index: Mapping[str, List[Tuple[str, int, str]]]) -> List[str]:
    types = _known_types()

    out: List[str] = []
    guards = []
    for found in _GUARD.finditer(text):
        lowest = found.group(4)
        guards.append(f"G: 부하 안전장치 · {_GUARD_WHEN[found.group(1).lower()]} (창을 연 때까지 하루) - "
                      f"멈춤 {found.group(2)}번 · 낮춤 {found.group(3)}번"
                      + (f" · 가장 낮게 {lowest.lower()}" if lowest.lower() != "x" else " · 낮춘 적 없음"))
    text = _GUARD.sub(" ", text)
    for found in _SPEED.finditer(text):
        level = found.group(1).lower()
        guards.append(f"R: 지난밤 파일을 읽은 빠르기 - 세기 {'모름' if level == 'x' else level} · "
                      + (f"기대(부하 시험)의 가운데 {found.group(2)}% · 가장 느린 계정 {found.group(3)}%" if found.group(2)
                         else "견줄 부하 시험이 없음"))
    text = _SPEED.sub(" ", text)
    after_z = False
    for token in re.split(r"[\s\[\]\-,]+", text):
        if not token or token.upper() == "SM" or not re.search(r"[A-Za-z0-9]", token):
            continue
        if re.fullmatch(r"\+\d+", token):
            out.append(f"  그 밖에 {token[1:]}가지 더 (터미널 위쪽 ▶ 줄에)")
            continue
        upper = token.upper()
        if re.fullmatch(r"V\d{3,4}(\.\d+)?", upper):
            out.append(f"{token}: 판 20xx.{upper[1:3]}.{upper[3:5]}{upper[5:]} 에서 보낸 것")
            continue
        if upper in _KIND_NAMES:
            after_z = upper == "Z"
            out.append(f"{upper}: {_KIND_NAMES[upper]}")
            continue
        if after_z and re.fullmatch(r"[WE]\d+", upper):
            out.append(f"  {'경고' if upper[0] == 'W' else '오류'} {upper[1:]}번")
            continue
        if len(token) == 5 and set(normalize(token)) <= set(ALPHABET):
            if index.get(normalize(token)) or not re.fullmatch(r"\d+", token):
                out += _places(token, index)
                continue
        if re.fullmatch(r"\d+(\.\d+)?", token):
            out.append(f"  숫자 {token}")
            continue
        if re.fullmatch(r"[A-Za-z]{1,4}", token):
            names = ", ".join(types.get(upper, [])) or "모르는 머리글자"
            out.append(f"  {upper}: 예외 종류 머리글자 ({names})")
            continue
        out.append(f"  {token}: ?")
    return out + guards
