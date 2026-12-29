"""SQLite 연결의 공통 규칙 (표본 · 스캔 DB 가 같은 규칙을 따르게).

## 왜 한 곳에 모았나

표본(`store`)·스캔(`scan_store`)·검색 색인 DB 가 각자 연결
함수를 갖고 있었다. 앞의 둘은 거의 같은 코드를 복사해 쓰고 있어서 **같은
경합 버그를 두 곳에서 따로 고쳐야 했고**(스키마를 만들기 전에 "만들었다"
표시를 하던 것), 검색 색인은 그 사이 나온 개선을 하나도 받지 못해 연결할
때마다 스키마를 다시 만들고 커밋했다 - NFS 위에서 앞의 둘이 이미 없앤 바로
그 비용이다. (검색 색인은 2026-12-06 부터 DB 가 아니라 gzip 글 파일이다 - `search_index`.)

DB 마다 다른 것은 **파일 위치와 스키마**뿐이다. 나머지 규칙은 여기 한 곳에
둔다:

- 스키마 확인은 프로세스당 한 번 (아래 `_INITIALIZED` 참고)
- 만드는 동안 잠금을 쥔다
- 위치에 맞는 journal 모드 (로컬은 WAL, 네트워크 파일시스템은 DELETE)
- 나중에 추가된 열을 채운다 (`add_missing_columns`)
"""

from __future__ import annotations

import logging
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Dict, Iterator, Optional, Sequence

from . import lock_log, paths, raw_names

logger = logging.getLogger(__name__)

# 잠금을 쥔 시간을 재는 시계 - 연결마다, 문장마다 본다.
_clock = time.monotonic

# UTF-8 이 아닌 이름도 넣고 찾게 (`raw_names`) - 이 프로세스의 모든 연결에 한 번.
sqlite3.register_adapter(str, raw_names.stored)

# 이미 스키마를 확인한 DB 파일. **이 프로세스 안에서만** 유효하다.
#
# 연결은 원래 부를 때마다 `executescript(SCHEMA)` + 이행 + `commit()`을 했다.
# 로컬 디스크에서는 무시할 만한 비용이지만, 데이터 디렉터리가 NFS 에 있고 저널이
# DELETE 모드면 그 commit 하나가 **저널 파일 생성·fsync·삭제 왕복**이 된다.
# GUI 는 5초마다, 스캔 작업자들은 체크포인트마다 연결하므로 그 비용이 그대로
# 화면 멈춤과 스캔 지연으로 나타났다.
#
# 스키마는 멱등이라 프로세스당 한 번이면 충분하다. 프로세스가 여럿이어도 각자
# 한 번씩 하므로 여전히 안전하다.
_INITIALIZED = set()
_INIT_LOCK = threading.Lock()

# 다른 연결이 쓰기 잠금을 쥐고 있을 때 기다리는 시간(초).
# 잠금을 기다리는 최대 시간. 데이터 디렉터리가 NFS 면 커밋 하나가 왕복 여러 번이라,
# 창을 연 직후처럼 수집·대시보드·스캔 상태가 한꺼번에 붙으면 10초로는 모자라
# 실기에서 "database is locked" 가 났다. 화면 스레드는 DB 를 열지 않으므로 길게
# 기다려도 창이 굳지 않는다.
CONNECT_TIMEOUT_SECONDS = 30

# 연결 하나가 기억해 둘 수 있는 페이지의 상한 (KiB). SQLite 기본은 2MB 다.
#
# 홈은 계정마다 30일치 표본을 읽는데, 표본은 15분마다 모든 계정 것이 한꺼번에
# 들어가므로 한 계정의 줄들이 표 전체에 흩어져 있다. 2MB 로는 다음 계정을 읽을
# 때 같은 페이지를 다시 파일에서 읽어야 해서, 실측(계정 20개, 90일)으로 18MB 인
# 30일치를 읽는 데 206MB 를 읽었다. 데이터 디렉터리가 NFS 면 그것이 네트워크
# 읽기다. 상한일 뿐이라 실제로 읽은 만큼만 쓰고, 연결을 닫으면 돌려준다.
CACHE_KIB = 64 * 1024

# 쓰기 잠금을 이만큼 넘게 쥔 트랜잭션은 로그에 남긴다 (어디서 · 몇 초 · 어느 스레드).
#
# 실기에서 수집기가 '스캔 DB 가 잠겨 있어 이번 서버 부하 표본은 건너뜁니다' 를 되풀이했는데,
# 누가 쓰기 잠금을 `CONNECT_TIMEOUT_SECONDS` 넘게 쥐는지 몰랐다. 쓰기는 첫 INSERT·UPDATE 에서
# 잠금을 잡고 commit 까지 놓지 않는다 - 그 사이가 남의 쓰기를 막는 시간이다. 잠금을 기다린
# 시간은 들지 않는다 (잡은 뒤부터 잰다). `diagnose` 가 이 줄을 자리별로 모은다.
LONG_WRITE_SECONDS = 10.0
# 묶어 읽기(`read_snapshot`)가 이만큼 쥐었으면 덩이 사이에서 한 번 놓는다 (`breathe`).
BREATHE_SECONDS = 1.0
LONG_WRITE_PREFIX = "쓰기 잠금을 오래 쥠: "
# 묶은 읽기(`read_snapshot`)를 그만큼 넘게 쥔 것. DELETE 저널(NFS)에서는 그동안 남의 commit 이
# 기다리므로, 쓰기를 막는 것은 같다 - `diagnose` 가 쓰기와 같은 줄에 '읽기' 로 모은다.
LONG_READ_PREFIX = "읽기 잠금을 오래 쥠: "


# 오류 보고 코드에 자리를 붙이는 열쇠 (`feedback.SITES_KEY` - 이 파일은 feedback 을 부르지 않는다).
SITES_KEY = "smvwp_sites"


def _caller() -> str:
    """트랜잭션을 연 코드 자리 `모듈.함수:줄` - 이 파일과 contextlib 밖의 첫 자리."""

    return _caller_at()[0]


def _caller_at():
    """`(모듈.함수:줄, (파일 경로, 줄))` - 뒤의 것은 오류 코드의 다섯 글자가 된다.

    2026-12-07 실기 `[SM W-VPMPR]` 처럼 잠금을 오래 쥔 경고가 코드만 왔을 때 어디서
    쥐었는지 몰랐다 - 글에만 있었다. 이제 코드에도 그 자리가 붙는다."""

    frame = sys._getframe(1)
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if module != __name__ and not module.startswith("contextlib"):
            name = module[len("smvwp."):] if module.startswith("smvwp.") else module
            return (f"{name}.{frame.f_code.co_name}:{frame.f_lineno}",
                    (frame.f_code.co_filename, frame.f_lineno))
        frame = frame.f_back
    return "?", None


# sqlite3 가 앞에 BEGIN 을 넣는 문장들 (`TimedConnection._take_write_lock`).
_WRITE_WORDS = ("INSERT", "UPDATE", "DELETE", "REPLACE")


def _note_hold(conn, mode: str, where: str, held: float, **more) -> None:
    lock_log.write(conn.data_dir, lock_log.HOLD, db=conn.db_label, mode=mode, where=where,
                   seconds=round(held, 1), thread=threading.current_thread().name, **more)


# SQLite 가 명령을 이만큼 돌 때마다 시계를 한 번 본다 (`_clock_into`).
TICK_STEPS = 100_000


def _clock_into(ticks: list) -> Callable[[], None]:
    """SQLite 가 도는 동안 부를 것 - 그때를 `ticks` 에 적는다. 첫 것이 문장이 **잠금을 얻어 돌기 시작한 때**다.

    `execute` 는 남이 놓기를 기다린 것과 첫 줄을 낼 때까지 읽은 것을 가르지 않는데, 기다린 시간은 '쥔 시간' 이
    아니다. 기다리는 동안에는 명령이 안 돈다.

    **파이썬 함수를 걸지 않는다** - 그 안에서 받은 Ctrl+C 는 sqlite3 가 삼켜 `interrupted` 오류로 바꾼다. 이것은
    파이썬 코드가 한 줄도 안 돌아 문장이 끝난 뒤 제대로 난다. `append` 는 None 을 줘서 문장을 끊지 않는다."""

    return map(ticks.append, iter(_clock, None)).__next__


class TimedCursor(sqlite3.Cursor):
    """묶지 않은 읽기 하나가 잠금을 쥔 시간도 남긴다 - DELETE 저널(NFS)에서는 다 읽을 때까지 남의 커밋이 기다린다.

    2026-12-29 실기 리포트의 '붙잡은 쪽을 못 찾은 것 117번': 한 바퀴를 통째로 읽는 문장은 어디에도 안 남았다."""

    conn: Optional["TimedConnection"] = None
    began: Optional[float] = None       # 잠금을 얻은 때. 다 읽었거나 재지 않는 문장이면 None

    def _over(self) -> None:
        began, self.began = self.began, None
        if began is not None and _clock() - began >= lock_log.HOLD_SECONDS:
            _note_hold(self.conn, "read", _caller(), _clock() - began)

    def fetchone(self):
        try:
            return super().fetchone()
        finally:
            self._over()

    def fetchall(self):
        try:
            return super().fetchall()
        finally:
            self._over()

    def __iter__(self):
        try:
            while True:
                try:
                    row = super().__next__()
                except StopIteration:
                    return
                yield row
        finally:
            self._over()


class TimedConnection(sqlite3.Connection):
    """쓰기 트랜잭션이 잠금을 쥔 시간을 재는 연결 (`LONG_WRITE_SECONDS` 를 넘으면 로그).

    sqlite3 는 첫 쓰기 문장 앞에 BEGIN 을 넣는다 - 문장 뒤 `in_transaction` 이 켜지면 시작,
    commit · rollback · `with` 끝 · close 에서 끝.

    첫 쓰기 문장은 **시작할 때부터** 잰다 (`_take_write_lock`). 예전에는 그 문장이 끝난 뒤부터 재서,
    수백만 줄을 지우는 DELETE 하나가 몇 분 쥐어도 0초로 적혔다 (2026-12-23)."""

    _write_started = None
    _write_where = ""
    _write_site = None
    _commit_began = None              # 커밋을 부른 때 - 그 뒤는 읽는 쪽이 끝나기를 기다린 시간이 대부분이다
    _ticks: Optional[list] = None     # 지금 문장이 돌던 때들 (`_clock_into`)
    db_label = ""
    data_dir: Optional[Path] = None   # 잠김 기록을 둘 곳 (`lock_log`)
    # 묶은 읽기 안인가 (`read_snapshot`) - 그 BEGIN 은 쓰기가 아니다. 쥔 시간은 따로 잰다.
    _snapshot = False
    _read_started = None
    _read_where = ""
    _read_site = None

    def _write_begun(self) -> None:
        if self._write_started is None and self.in_transaction and not self._snapshot:
            self._write_started = _clock()
            self._write_where, self._write_site = _caller_at()

    def _write_ended(self) -> None:
        started, self._write_started = self._write_started, None
        if started is None:
            return
        now = _clock()
        held = now - started
        if held >= lock_log.HOLD_SECONDS:
            commit = now - self._commit_began if self._commit_began is not None else 0.0
            _note_hold(self, "write", self._write_where, held, commit=round(commit, 1))
        if held >= LONG_WRITE_SECONDS:
            logger.warning("%s%.1f초 - %s - %s (%s)", LONG_WRITE_PREFIX, held, self.db_label or "?",
                           self._write_where, threading.current_thread().name,
                           extra={SITES_KEY: [self._write_site] if self._write_site else []})

    def _take_write_lock(self, args) -> None:
        """쓰기 문장이 트랜잭션을 여는 참이면 잠금부터 잡고 그때부터 잰다.

        sqlite3 가 넣는 BEGIN 은 잠금을 문장 안에서 잡아 기다린 시간과 쥔 시간을 가를 수 없다.
        어차피 그 문장이 처음에 잡을 잠금이라 `BEGIN IMMEDIATE` 로 먼저 잡아도 더 오래 쥐지 않는다."""

        if (args and isinstance(args[0], str) and not self.in_transaction
                and self.isolation_level is not None
                and args[0].lstrip()[:7].upper().startswith(_WRITE_WORDS)):
            super().execute("BEGIN IMMEDIATE")
            self._write_begun()

    # 읽기가 잠겨 있을 때 쉬었다 다시 하는 초들 (`patient`) - 비면 예전처럼 바로 오류.
    patience: Sequence[float] = ()

    def execute(self, *args, **kwargs):
        self._take_write_lock(args)
        # 쓰기는 부르는 쪽이 되돌리고 다시 한다 (`detail_scan._write_retrying`). 묶은 읽기 안도 아니다.
        waits = [] if self.in_transaction else list(self.patience)
        while True:
            cursor = self.cursor(TimedCursor)
            if self._ticks:
                self._ticks.clear()
            try:
                cursor.execute(*args, **kwargs)
                break
            except sqlite3.OperationalError as exc:
                if not waits or self.in_transaction or not passes(exc):
                    raise
                _wait_out(waits, "읽으려는데", self.db_label, self.data_dir, "read", exc)
        if self._ticks is not None and not self.in_transaction:
            cursor.conn, cursor.began = self, self._ticks[0] if self._ticks else _clock()
        self._write_begun()
        return cursor

    def executemany(self, *args, **kwargs):
        self._take_write_lock(args)
        cursor = super().executemany(*args, **kwargs)
        self._write_begun()
        return cursor

    def executescript(self, *args, **kwargs):
        # 스크립트는 열린 트랜잭션을 먼저 commit 한다.
        self._write_ended()
        cursor = super().executescript(*args, **kwargs)
        self._write_begun()
        return cursor

    def commit(self):
        self._commit_began = _clock()
        try:
            return super().commit()
        except BaseException:
            # 읽는 쪽이 `CONNECT_TIMEOUT_SECONDS` 넘게 있어 커밋이 잠김으로 끝났다. 트랜잭션은 열린 채고, SQLite 는
            # 남의 **읽기까지** 막는 잠금(PENDING)을 쥐고 있다 - 부르는 쪽이 오류만 적고 넘어가면 이 연결이 닫힐 때까지
            # 아무도 DB 를 못 쓴다. 밤새 열어 두는 연결이면 그 밤이다 (2026-12-26 - 차례를 까는 기록 하나로 그 밤의 모든
            # 계정이 'database is locked'). 못 넣은 것은 예외로 이미 알렸으니 여기서 놓는다.
            let_go(self)
            raise
        finally:
            self._write_ended()
            self._commit_began = None

    def rollback(self):
        try:
            return super().rollback()
        finally:
            self._write_ended()

    def close(self):
        try:
            return super().close()
        finally:
            self._write_ended()

    def __exit__(self, exc_type, exc, tb):
        self._commit_began = _clock() if exc_type is None else None
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            if not self.in_transaction:
                self._write_ended()
            self._commit_began = None


def is_busy(exc: BaseException) -> bool:
    """다른 연결이 잡고 있어 못 한 것인가 (잠시 뒤 다시 하면 되는 실패)."""

    text = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in text or "busy" in text)


# 데이터 폴더(NFS)가 잠깐 삐끗할 때 SQLite 가 내는 글 - 서버 전환 · 끊긴 핸들 · 잠금 서버의 재시작.
_PASSING_TEXTS = ("disk i/o error", "unable to open database file", "locking protocol")


def passes(exc: BaseException) -> bool:
    """잠시 뒤 다시 하면 되는 실패인가 - 잠김(`is_busy`)과 NFS 가 잠깐 삐끗한 것. **스캔 프로세스가 쓴다.**

    예전에는 잠김만 다시 해서, 그사이 'disk I/O error' 한 번이면 그 계정의 밤이 끝났다 (2026-12-26). 디스크가 찬 것 ·
    깨진 것 · 읽기 전용은 기다린다고 되지 않는다. 창은 쓰지 않는다 - 다음 차례에 다시 읽는다."""

    return is_busy(exc) or (isinstance(exc, sqlite3.OperationalError)
                            and any(text in str(exc).lower() for text in _PASSING_TEXTS))


def let_go(conn: sqlite3.Connection) -> None:
    """열린 트랜잭션을 되돌려 잠금을 놓는다 - 실패해도 예외를 내지 않는다.

    쓰다 난 오류를 삼키고 넘어가는 자리(덤으로 남기는 기록)는 반드시 이것을 부른다 - 안 놓으면 그 연결이 쉬는 동안 남이
    다 기다린다 (`TimedConnection.commit`)."""

    try:
        if conn.in_transaction:
            conn.rollback()
    except sqlite3.Error:  # pragma: no cover - 되돌리기도 안 되는 연결 (파일이 사라짐 등)
        logger.warning("스캔 DB 의 열린 쓰기를 되돌리지 못했습니다", exc_info=True)


def connect(
    path: Path,
    data_dir: Path,
    initialize: Callable[[sqlite3.Connection], None],
) -> sqlite3.Connection:
    """DB 하나에 연결한다. 이 프로세스에서 처음이면 `initialize` 로 스키마를 만든다.

    **만드는 동안 잠금을 쥐고 있어야 한다.** 예전에는 표시만 먼저 해 두고
    잠금을 놓았는데, 그 사이에 들어온 다른 스레드는 "이미 됐다"고 보고 빈 DB 를
    그대로 받아 갔다 - 새 데이터 디렉터리에서 창을 처음 열면 작업 스레드 몇이
    동시에 들어오므로 실제로 `no such table` 이 났다.
    """

    data_dir.mkdir(parents=True, exist_ok=True)
    # 파일이 없었으면 기억과 상관없이 다시 만든다. 창이 떠 있는 동안 누가 DB 파일을
    # 지우면 연결이 빈 파일을 새로 만드는데, '이미 만들었다' 는 기억만 믿으면 창을
    # 다시 켤 때까지 모든 화면이 `no such table` 이다.
    existed = path.exists()
    conn = sqlite3.connect(str(path), timeout=CONNECT_TIMEOUT_SECONDS, factory=TimedConnection)
    conn.db_label = path.name
    conn.data_dir = data_dir
    conn.row_factory = sqlite3.Row
    conn._ticks = []
    conn.set_progress_handler(_clock_into(conn._ticks), TICK_STEPS)
    key = str(path)
    try:
        # 연결마다의 설정이라 파일에는 아무것도 쓰지 않는다 (잠금도 안 잡는다).
        conn.execute(f"PRAGMA cache_size = -{CACHE_KIB}")
    except BaseException:
        conn.close()
        raise
    try:
        with _INIT_LOCK:
            if key not in _INITIALIZED or not existed:
                apply_journal_mode(conn, data_dir)
                initialize(conn)
                conn.commit()
                _INITIALIZED.add(key)
    except BaseException:
        # 실패하면 "만들었다" 로 남기지 않는다 (다음 연결이 다시 해 본다).
        # 열어 둔 연결은 닫는다 - 윈도우에서는 열린 파일을 못 지운다.
        conn.close()
        raise
    return conn


# 스캔 프로세스가 잠긴 DB 를 기다리는 초들 - 한 번마다 `CONNECT_TIMEOUT_SECONDS` 는 따로 기다린다.
PATIENT_WAITS = (5.0, 15.0, 30.0, 60.0)
_sleep = time.sleep


def _wait_out(waits: list, what: str, label: str, data_dir: Optional[Path], op: str, exc: BaseException) -> None:
    wait = waits.pop(0)
    if is_busy(exc):
        lock_log.write(data_dir, lock_log.WAIT, db=label, op=op, where=_caller(), seconds=wait,
                       thread=threading.current_thread().name)
        logger.info("%s DB 가 잠겨 있습니다 (%s) - %.0f초 뒤 다시", what, label or "?", wait)
    else:      # 잠김 이야기(`lock_log`)가 아니다 - 누가 붙잡은 것이 아니라 저장소가 삐끗했다
        logger.warning("%s DB 가 말을 듣지 않습니다 (%s, %s) - %.0f초 뒤 다시", what, label or "?", exc, wait)
    _sleep(wait)


def retry_busy(conn: sqlite3.Connection, write, waits: Optional[Sequence[float]] = None):
    """`write()` 한 트랜잭션을 - 잠기면(또는 `passes`) 되돌리고 쉬었다 다시. 다 써도 안 되면 그 오류."""

    left = list(PATIENT_WAITS if waits is None else waits)
    while True:
        try:
            return write()
        except sqlite3.OperationalError as exc:
            let_go(conn)
            if not left or not passes(exc):
                raise
            _wait_out(left, "쓰려는데", getattr(conn, "db_label", ""), getattr(conn, "data_dir", None), "write", exc)
        except BaseException:
            let_go(conn)
            raise


def patiently(work, data_dir: Optional[Path] = None, waits: Optional[Sequence[float]] = None):
    """`work()` 를 통째로 - 잠겨 있으면(또는 `passes`) 쉬었다 **처음부터** 다시. 연결은 `work` 가 스스로 연다.

    스캔을 시작하며 차례를 정하는 일처럼 여러 번 읽는 것에. 예전에는 그때 DB 가 30초 넘게 잠겨 있으면 계정을 하나도 못
    돌고 실행째 끝났다 (2026-12-26)."""

    left = list(PATIENT_WAITS if waits is None else waits)
    while True:
        try:
            return work()
        except sqlite3.OperationalError as exc:
            if not left or not passes(exc):
                raise
            _wait_out(left, "읽으려는데", "scan", data_dir, "read", exc)


@contextmanager
def patient(connect_fn: Callable[[Path], sqlite3.Connection], data_dir: Path) -> Iterator[sqlite3.Connection]:
    """`session` 과 같되 여는 것도 읽는 것도 잠겨 있으면 기다렸다 다시 - **스캔 프로세스용.**

    2026-12-23 실기 `E-8M06C-TD5V3-OE` (계정 상태 읽기) · `E-8M06C-9WJDM-OE` (연결의 첫 PRAGMA):
    DELETE 저널에서는 남이 크게 쓰는 동안 읽기도 막히는데, 다시 하는 것은 '잰 것 넣기' 뿐이라 읽기
    하나가 계정의 밤을 끝냈다. 창은 쓰지 않는다 - 다음 차례에 다시 읽으면 된다."""

    waits = list(PATIENT_WAITS)
    while True:
        try:
            conn = connect_fn(data_dir)
            break
        except sqlite3.OperationalError as exc:
            if not waits or not passes(exc):
                raise
            _wait_out(waits, "열려는데", "scan", data_dir, "open", exc)
    if isinstance(conn, TimedConnection):
        conn.patience = PATIENT_WAITS
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def session(connect_fn: Callable[[Path], sqlite3.Connection], data_dir: Path) -> Iterator[sqlite3.Connection]:
    """연결을 열고, 블록이 끝나면 **닫는다.**

    `with conn:` 과 헷갈리면 안 된다 - sqlite3 연결의 `with` 는 커밋/되돌리기만
    하고 **닫지 않는다.** 그렇게 쓰면 연결이 남아 윈도우에서는 파일을 못 지우고,
    NFS 위에서는 잠금이 오래 남는다. 그래서 이름을 따로 둔다.

    각 DB 모듈의 `session(data_dir)` 이 이것을 부른다."""

    conn = connect_fn(data_dir)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def read_snapshot(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """블록 안의 읽기를 **한 번의 읽기 트랜잭션**으로 묶는다 (읽기 전용 블록에만).

    자동 커밋에서는 SELECT 하나마다 공유 잠금을 잡고 놓는다. 데이터 디렉터리가
    NFS 면 그 하나가 fcntl 잠금 왕복 몇 번이고, 스캔 상태 한 번에 문이 120개를
    넘었다 (스캔 중에는 5초마다). 묶으면 잠금을 한 번 잡고, 덤으로 모든 계정을
    **같은 시점**으로 본다 - 계정 하나를 읽는 사이에 스캔이 다음 계정을 써도
    섞이지 않는다.

    대가는 잠금을 쥔 시간이다. DELETE 저널이면 그동안 다른 프로세스의 커밋이
    기다린다(최대 `CONNECT_TIMEOUT_SECONDS`). 그래서 문이 많고 짧은 읽기에만
    쓰고, 세대 전체를 읽는 긴 읽기(헬스체크 등)에는 쓰지 않는다.

    **안에서 쓰지 않는다.** 읽던 트랜잭션이 쓰기로 올라가려 할 때 다른 쓰기가
    기다리고 있으면 SQLite 는 기다리지 않고 곧바로 "database is locked" 를 준다
    (서로를 기다리는 꼴이라). 끝은 되돌리기다 - 읽기만 했으니 잠금을 놓을 뿐이다.

    쥔 시간이 `LONG_WRITE_SECONDS` 를 넘으면 `읽기 잠금을 오래 쥠:` 으로 남긴다. 예전에는
    연결(`TimedConnection`)이 이 트랜잭션도 쓰기로 세어 '쓰기 잠금을 오래 쥠' 으로 났다
    (2026-12-07 실기 `get_status_snapshot` 19.6초 - 실은 읽기였다). 안에서 긴 읽기를 해야
    하면 `paused` 로 잠깐 놓는다.
    """

    _snapshot_begin(conn)
    try:
        yield conn
    finally:
        _snapshot_end(conn)


@contextmanager
def paused(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """`read_snapshot` 안에서 긴 읽기를 할 때 - 쥔 읽기 잠금을 놓고, 끝나면 다시 잡는다.

    DELETE 저널(NFS)에서는 읽기 잠금을 쥔 동안 남의 commit 이 기다리고, 기다리는 쓰기가
    잡은 PENDING 때문에 **새 읽기도** 못 들어온다. 블록 안의 읽기는 문마다 따로 잠근다 -
    그 사이 같은 시점은 포기한다 (그 계정 하나의 값만)."""

    _snapshot_end(conn)
    try:
        yield conn
    finally:
        _snapshot_begin(conn)


def breathe(conn: sqlite3.Connection, after: float = BREATHE_SECONDS) -> None:
    """`read_snapshot` 안에서 한 덩이(계정 하나)를 읽고 나서 - 쥔 지 `after` 초가 넘었으면 놓았다 다시 잡는다.

    덩이가 몇 개든 NFS 가 빠르면 한 번의 읽기 그대로고, 느리면 기다리던 commit 이 덩이 사이에 들어간다.
    덩이 하나는 여전히 같은 시점이다."""

    started = conn._read_started if isinstance(conn, TimedConnection) else None
    if started is not None and _clock() - started >= after:
        _snapshot_end(conn)
        _snapshot_begin(conn)


def _snapshot_begin(conn: sqlite3.Connection) -> None:
    timed = isinstance(conn, TimedConnection)
    if timed:
        conn._snapshot = True     # 쓰기로 세지 않는다 (`TimedConnection._write_begun`)
        where, site = _caller_at()
    try:
        conn.execute("BEGIN")
        # BEGIN 은 잠금을 안 잡는다 - 첫 읽기가 잡는다. 그것을 여기서 하고 **잡은 뒤부터** 잰다. 예전에는 30초를 기다리다
        # 못 읽은 쪽이 '읽기 잠금을 30.1초 쥠' 으로 남아, 막힌 쪽이 막은 쪽으로 보였다 (2026-12-29 실기 리포트).
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
    except BaseException:
        if timed:
            conn._snapshot = False
        let_go(conn)
        raise
    if timed:
        conn._read_started = _clock()
        conn._read_where, conn._read_site = where, site


def _snapshot_end(conn: sqlite3.Connection) -> None:
    try:
        conn.rollback()
    finally:
        if isinstance(conn, TimedConnection):
            started, conn._read_started = conn._read_started, None
            conn._snapshot = False
            held = _clock() - started if started is not None else 0.0
            if held >= lock_log.HOLD_SECONDS:
                _note_hold(conn, "read", conn._read_where, held)
            if held >= LONG_WRITE_SECONDS:
                logger.warning("%s%.1f초 - %s - %s (%s)", LONG_READ_PREFIX, held,
                               conn.db_label or "?", conn._read_where,
                               threading.current_thread().name,
                               extra={SITES_KEY: [conn._read_site] if conn._read_site else []})


def apply_journal_mode(conn: sqlite3.Connection, data_dir: Path) -> str:
    """이 위치에 안전한 journal 모드로 맞춘다. 최종 모드를 돌려준다.

    ## 왜 먼저 읽어 보는가

    `journal_mode`는 **DB 파일에 영구 저장되는 값**이다. 이미 원하는 모드면
    바꿀 이유가 없는데, 그냥 `PRAGMA journal_mode=...`를 쓰면 쓰기 잠금을
    잡으려 든다.

    ## 왜 예외를 삼키는가

    WAL에서 다른 모드로 바꾸려면 **다른 연결이 하나도 없어야** 한다. 있으면
    `database is locked`가 난다. 이 프로그램은 수집기(cron)·야간 스캔·GUI·
    알림기가 같은 DB를 건드리므로 그 상황이 일상이다.

    여기서 예외를 올리면 **연결 자체가 실패해 수집도 화면도 통째로 멈춘다.**
    실제로 그랬다 - GUI가 5초마다 연결하면서 매번 `timeout=10`만큼 기다렸다
    실패해 화면이 끊겼다. 모드를 못 바꾼 것은 다음 기회에 바꾸면 되는 일이고,
    지금 할 일은 있는 그대로라도 여는 것이다. 실제 모드는 진단이 보여 준다.
    """

    desired = paths.journal_mode_for(data_dir)
    try:
        current = conn.execute("PRAGMA journal_mode").fetchone()[0]
    except sqlite3.Error:  # pragma: no cover - 방어적 처리
        current = ""

    if str(current).lower() == desired.lower():
        return desired

    try:
        return conn.execute(f"PRAGMA journal_mode={desired}").fetchone()[0]
    except sqlite3.Error as exc:
        logger.warning(
            "journal 모드를 %s로 바꾸지 못했습니다 (%s). 지금은 %s로 씁니다 - "
            "데이터 디렉터리가 네트워크 파일시스템이면 다른 프로세스를 모두 "
            "멈춘 뒤 다시 열어야 바뀝니다.",
            desired, exc, current or "알 수 없음",
        )
        return str(current)


def journal_mode(path: Path) -> Optional[str]:
    """지금 DB가 실제로 쓰고 있는 journal 모드 (진단용). 못 읽으면 None."""

    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(str(path), timeout=2)
    except sqlite3.Error:
        return None
    try:
        return conn.execute("PRAGMA journal_mode").fetchone()[0]
    except sqlite3.Error:  # pragma: no cover
        return None
    finally:
        conn.close()


def add_missing_columns(conn: sqlite3.Connection, table: str, columns: Dict[str, str]) -> None:
    """나중에 추가된 열을 채운다.

    `CREATE TABLE IF NOT EXISTS`는 이미 있는 표에 열을 더해 주지 않으므로, 기존
    데이터 디렉터리에서도 열리도록 따로 채운다. (데이터를 지우고 다시 만들게
    하면 그동안 쌓인 이력이 날아간다.)

    표와 열 이름은 코드에 박힌 상수만 받는다 - SQL 에 그대로 들어가기 때문이다.
    """

    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for column, sql_type in columns.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")
