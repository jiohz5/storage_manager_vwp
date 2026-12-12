"""백업 계정의 폴더 기억 - 바뀌지 않은 폴더는 다시 읽지 않는다 (2026-12-13, 사용자 결정).

## 왜

사용자: "백업 계정은 용량은 엄청 크고 파일도 많지만 백업할 때만 쓰이기 때문에, 한 번 스캐닝을
마치고 나면 새롭게 백업된 데이터들만 새로이 스캐닝하면 되지 않을까" - 그리고 "백업은 새로이
쓰기만 해, 덮지 않고. 원래 있던 것의 변형이 사실 없을 확률이 매우 높은 거지".

## 어떻게

폴더 안에 파일이나 하위 폴더가 생기거나 지워지면(이름이 바뀌어도) 그 폴더의 수정 시각(mtime)이
바뀐다. 순회는 이미 폴더마다 stat 을 한 번 한다 (폴더 자신의 블록). 그 시각이 지난번에 읽었을
때와 같으면 폴더를 다시 읽지 않고 (scandir 도, 파일마다의 stat 도 없이) 지난번에 읽은 것 - 바로
든 파일의 블록 · 수 · 주인 · 큰 파일 · 검증 파일 · 이름, 그리고 하위 폴더 이름 - 을 그대로 쓴다.
하위 폴더로는 늘 내려가 본다 - 깊은 곳에 새로 든 것은 그 폴더의 시각이 말해 준다. 그래서 결과
(크기 · 폴더 기록 · 사람별 · 큰 파일 · 이름 목록 …)는 다 읽은 것과 같은 모양이다.

놓치는 것은 하나다 - 파일을 **제자리에서** 고쳐 쓰면 (덧붙이기 · 덮어쓰기) 폴더 시각은 그대로다.
백업 계정은 그러지 않는다는 것이 사용자의 답이고, 그래도 폴더마다 `backup_reread_days` (기본
30일) 에서 그 두 배 사이에 한 번은 다시 읽는다 - 경로마다 흩뜨려 한 밤에 몰리지 않게.

기억하지 않는 폴더 (늘 다시 읽음): 하드링크가 든 폴더 (같은 파일을 두 번 세지 않는 검사가 순회
전체에 걸친 것이라), 못 읽은 항목이 있던 폴더, 이름 목록을 켰는데 기억에 이름이 없는 폴더.

## 어디에

`<data>/dirmemo/<계정 id>.db` - 계정마다 SQLite 하나. 스캔만 열고 창은 열지 않는다. 체크포인트
하나를 걷기 전에 그 아래의 기억을 한 번에 읽고 (`load`), 걷고 나서 새로 읽은 폴더와 없어진
폴더만 한 트랜잭션으로 쓴다 (`save`). 쓰지 못해도 (잠김 · NFS) 스캔은 그대로다 - 다음에 그 폴더를
다시 읽을 뿐이다. 프로젝트 계정에는 쓰지 않는다 - 낮에 사람들이 파일을 제자리에서 고친다.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import sqlite_db

logger = logging.getLogger(__name__)

MEMO_DIR = "dirmemo"
DEFAULT_REREAD_DAYS = 30
# 기억 하나를 zlib 로 - 빠른 쪽 (밤 순회의 CPU 를 아낀다). 이름이 들면 몇 배 줄어든다.
COMPRESS_LEVEL = 1
DAY = 86400

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dirs (
    path BLOB PRIMARY KEY,
    mtime_ns INTEGER NOT NULL,
    ctime_ns INTEGER NOT NULL,
    read_at REAL NOT NULL,
    data BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS passes (
    generation INTEGER PRIMARY KEY,
    read_dirs INTEGER NOT NULL DEFAULT 0,
    reused_dirs INTEGER NOT NULL DEFAULT 0
);
"""


def memo_dir(data_dir: Path) -> Path:
    return Path(data_dir) / MEMO_DIR


def db_path(data_dir: Path, account_id: str) -> Path:
    return memo_dir(data_dir) / f"{account_id}.db"


def _initialize(conn) -> None:
    conn.executescript(_SCHEMA)


def session(data_dir: Path, account_id: str):
    """`with dir_memo.session(data_dir, account_id) as conn:` - 블록이 끝나면 닫는다."""

    path = db_path(data_dir, account_id)
    folder = memo_dir(data_dir)
    return sqlite_db.session(lambda _dir: sqlite_db.connect(path, folder, _initialize), folder)


_SEP = os.fsencode(os.sep)
_AFTER_SEP = bytes([_SEP[0] + 1])   # '/' 다음 글자 '0' (윈도우의 '\\' 다음은 ']')


def _key(path: str) -> bytes:
    return os.fsencode(path.rstrip("/" + os.sep) or path)


def _range(path: str) -> Tuple[bytes, bytes, bytes]:
    """이 폴더와 그 아래 - 바이트 순서로 `p/` 이상 `p0` 미만 (구분자 다음 글자까지)."""

    key = _key(path)
    return key, key + _SEP, key + _AFTER_SEP


@dataclass
class Listing:
    """폴더 하나를 읽은 것 - 순회가 다시 읽지 않고 쓸 수 있는 만큼.

    블록은 512바이트 단위 (`walker.disk_blocks`), 폴더 자신의 블록은 빼고 바로 든 파일만."""

    subdirs: List[str] = field(default_factory=list)   # 하위 폴더 이름 (빼기 전 - 빼는 규칙은 그때그때)
    blocks: int = 0
    files: int = 0
    logical: int = 0
    newest: float = 0.0
    days: Dict[int, int] = field(default_factory=dict)     # 수정한 날(epoch//DAY) -> 블록
    owners: Dict[int, List[int]] = field(default_factory=dict)   # uid -> [블록, 파일 수]
    big: List[Tuple[int, str]] = field(default_factory=list)     # (KB, 이름) - 큰 파일 후보
    verify: List[Tuple[str, int, float]] = field(default_factory=list)   # (이름, 바이트, 시각)
    names: Optional[List[str]] = None   # 파일 이름 (이름 목록을 켰을 때만)

    def cold_blocks(self, cold_before: float) -> int:
        """`cold_before` 보다 오래된 파일의 블록 - 날 단위라 경계의 하루는 '안 오래됨' 으로 본다."""

        return sum(blocks for day, blocks in self.days.items() if (day + 1) * DAY <= cold_before)

    def pack(self) -> bytes:
        doc = {
            "d": self.subdirs, "b": self.blocks, "f": self.files, "l": self.logical,
            "n": self.newest, "t": [[day, blocks] for day, blocks in self.days.items()],
            "o": [[uid, tally[0], tally[1]] for uid, tally in self.owners.items()],
            "g": [list(item) for item in self.big], "v": [list(item) for item in self.verify],
        }
        if self.names is not None:
            doc["x"] = self.names
        # ensure_ascii - UTF-8 이 아닌 이름(surrogateescape)도 그대로 오간다.
        return zlib.compress(json.dumps(doc, ensure_ascii=True, separators=(",", ":")).encode("ascii"),
                             COMPRESS_LEVEL)

    @classmethod
    def unpack(cls, data: bytes) -> "Listing":
        doc = json.loads(zlib.decompress(data).decode("ascii"))
        return cls(
            subdirs=doc["d"], blocks=doc["b"], files=doc["f"], logical=doc["l"], newest=doc["n"],
            days={day: blocks for day, blocks in doc["t"]},
            owners={uid: [blocks, count] for uid, blocks, count in doc["o"]},
            big=[(kb, name) for kb, name in doc["g"]],
            verify=[(name, size, mtime) for name, size, mtime in doc["v"]],
            names=doc.get("x"),
        )


def _stamp(info) -> Tuple[int, int]:
    return int(info.st_mtime_ns), int(info.st_ctime_ns)


def reread_after(path: str, days: int) -> float:
    """이 폴더를 다시 읽기까지의 초 - `days` 에서 그 두 배 사이, 경로마다 다르게 (한 밤에 몰리지 않게)."""

    spread = zlib.crc32(os.fsencode(path)) % 1000 / 1000.0
    return days * DAY * (1.0 + spread)


class Memo:
    """체크포인트 하나를 걷는 동안의 기억 - 읽어 둔 것과, 새로 읽은 것.

    여러 순회 스레드가 함께 쓴다 (`note` 는 잠금 안에서)."""

    def __init__(self, rows: Dict[bytes, tuple], reread_days: int, now: Optional[float] = None):
        self._rows = rows
        self._reread_days = reread_days
        self._now = time.time() if now is None else now
        self._lock = threading.Lock()
        self._written: List[tuple] = []
        self._removed: List[str] = []    # 이 폴더와 그 아래를 지운다
        self._forget: List[bytes] = []   # 이 폴더 자신만 지운다
        self.reused = 0
        self.read = 0

    def __len__(self) -> int:
        return len(self._rows)

    def reuse(self, path: str, info, want_names: bool) -> Optional[Listing]:
        """지난번 읽은 그대로면 그것을, 아니면 None (다시 읽어야 함)."""

        row = self._rows.get(_key(path))
        if row is None:
            return None
        mtime_ns, ctime_ns, read_at, data = row
        if (mtime_ns, ctime_ns) != _stamp(info):
            return None
        if self._now - read_at >= reread_after(path, self._reread_days):
            return None
        try:
            listing = Listing.unpack(data)
        except (ValueError, KeyError, TypeError, zlib.error):
            logger.warning("폴더 기억을 풀지 못했습니다 - 다시 읽습니다: %s", path, exc_info=True)
            return None
        if want_names and listing.names is None:
            return None
        with self._lock:
            self.reused += 1
        return listing

    def note(self, path: str, info, listing: Listing, memorable: bool = True) -> None:
        """다시 읽은 폴더. `memorable` 이 거짓이면 (하드링크 · 못 읽은 항목) 기억하지 않고 지난
        기억도 지운다 - 다음에도 읽는다.

        지난 기억에 있던 하위 폴더가 이제 없으면 그 아래 기억도 지운다."""

        key = _key(path)
        old = self._rows.get(key)
        gone: List[str] = []
        if old is not None:
            try:
                before = Listing.unpack(old[3]).subdirs
            except (ValueError, KeyError, TypeError, zlib.error):
                before = []
            now_there = set(listing.subdirs)
            gone = [os.path.join(path, name) for name in before if name not in now_there]
        row = None
        if memorable:
            mtime_ns, ctime_ns = _stamp(info)
            row = (key, mtime_ns, ctime_ns, self._now, listing.pack())
        with self._lock:
            self.read += 1
            if row is not None:
                self._written.append(row)
            elif old is not None:
                self._forget.append(key)   # 이 폴더 자신만 - 아래는 그대로 둔다
            self._removed.extend(gone)

    def pending(self) -> Tuple[List[tuple], List[str], List[bytes]]:
        with self._lock:
            return list(self._written), list(self._removed), list(self._forget)


def load(data_dir: Path, account_id: str, root: str, reread_days: int) -> Memo:
    """`root` 와 그 아래의 기억을 한 번에 읽는다. 못 읽으면 빈 기억 (그 체크포인트는 다 읽는다)."""

    rows: Dict[bytes, tuple] = {}
    key, low, high = _range(root)
    try:
        with session(data_dir, account_id) as conn:
            for row in conn.execute(
                    "SELECT path, mtime_ns, ctime_ns, read_at, data FROM dirs "
                    "WHERE path = ? OR (path >= ? AND path < ?)", (key, low, high)):
                rows[bytes(row[0])] = (row[1], row[2], row[3], bytes(row[4]))
    except (sqlite3.Error, OSError):
        logger.warning("폴더 기억을 읽지 못했습니다 - 이 체크포인트는 다 읽습니다: %s", root,
                       exc_info=True)
        rows = {}
    return Memo(rows, reread_days)


def save(data_dir: Path, account_id: str, memo: Memo, generation: Optional[int] = None) -> bool:
    """새로 읽은 폴더와 없어진 폴더를 한 트랜잭션으로. 못 쓰면 False (스캔은 그대로)."""

    written, removed, forget = memo.pending()
    if not written and not removed and not forget and not (memo.read or memo.reused):
        return True
    try:
        with session(data_dir, account_id) as conn:
            for path in removed:
                key, low, high = _range(path)
                conn.execute("DELETE FROM dirs WHERE path = ? OR (path >= ? AND path < ?)",
                             (key, low, high))
            conn.executemany("DELETE FROM dirs WHERE path = ?", [(key,) for key in forget])
            conn.executemany(
                "INSERT OR REPLACE INTO dirs (path, mtime_ns, ctime_ns, read_at, data) "
                "VALUES (?, ?, ?, ?, ?)", written)
            if generation is not None:
                conn.execute("INSERT OR IGNORE INTO passes (generation) VALUES (?)", (generation,))
                conn.execute(
                    "UPDATE passes SET read_dirs = read_dirs + ?, reused_dirs = reused_dirs + ? "
                    "WHERE generation = ?", (memo.read, memo.reused, generation))
                conn.execute("DELETE FROM passes WHERE generation < ?", (generation - 10,))
            conn.commit()
        return True
    except (sqlite3.Error, OSError):
        logger.warning("폴더 기억을 남기지 못했습니다 (다음에 다시 읽습니다): %s 폴더 %d개",
                       account_id, len(written), exc_info=True)
        return False


@dataclass
class Store:
    """한 계정의 폴더 기억 - 체크포인트마다 `load` 하고 걷고 나서 `save`."""

    data_dir: Path
    account_id: str
    reread_days: int = DEFAULT_REREAD_DAYS
    generation: Optional[int] = None

    def load(self, root: str) -> Memo:
        return load(self.data_dir, self.account_id, root, self.reread_days)

    def save(self, memo: Memo) -> bool:
        return save(self.data_dir, self.account_id, memo, self.generation)


def pass_counts(data_dir: Path, account_id: str, generation: int) -> Optional[Tuple[int, int]]:
    """`(다시 읽은 폴더, 그대로라 안 읽은 폴더)` - 이 바퀴의 것. 기억이 없으면 None."""

    if not db_path(data_dir, account_id).exists():
        return None
    try:
        with session(data_dir, account_id) as conn:
            row = conn.execute("SELECT read_dirs, reused_dirs FROM passes WHERE generation = ?",
                               (generation,)).fetchone()
    except (sqlite3.Error, OSError):
        return None
    return (row[0], row[1]) if row else None
