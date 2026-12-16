"""파일·폴더 **이름** 목록과 그 검색 (내용은 저장하지 않는다).

DESIGN.md 1부 6절: 목적은 "어디 있는지 찾기"이지 내용 검색이 아니다. 파일을 열지 않으므로
읽기 전용 원칙도 그대로다.

## 2026-12-06 다시 켬 - 크기 순회가 남긴다 (사용자 결정)

예전 색인(2026-11-20 보류)은 켠 계정을 밤마다 크기 순회와 **따로** 한 번 더 훑고, 파일마다
NFS 위 SQLite 한 파일(`search_index.db`)에 써 넣었다. 밤이 길어지고, 그 DB 를 여는 창이
잠금에 걸려 멈췄다.

이제는 크기를 재는 순회(`walker`)가 디렉터리를 읽을 때 본 이름을 그대로 적는다 - 더 훑지
않는다. 그리고 DB 가 아니라 gzip 글 파일이다 - 잠금이 없고, 쓰기 권한이 없는 사람도 읽는다.

    <data>/names/<계정>.gz          마지막으로 끝까지 잰 바퀴의 이름 (한 줄에 경로 하나,
                                    폴더는 '/' 로 끝남)
    <data>/names/<계정>.json        그 목록의 머리 (바퀴, 끝난 때, 줄 수, 크기, 일부인가)
    <data>/names/<계정>.g<바퀴>/    재는 중인 바퀴의 조각 - 체크포인트마다 `<id>.gz` 하나.
                                    바퀴가 끝나면 이어 붙여 위 파일로 (`merge`)

gzip 은 조각을 바이트 그대로 이어 붙여도 올바른 파일이다 (멤버 여럿) - 끝에 다시 압축하지
않는다.

## 두 번 적지도, 빠뜨리지도 않는다

체크포인트가 시간 초과로 끊기면 끝내지 못한 바로 아래 폴더들을 새 체크포인트로 다시 잰다
(`detail_scan._save_outcome`). 그 폴더들 **안에서** 본 이름은 다시 잴 때 또 나오므로 버리고
(`keep_after_timeout`), 체크포인트 자리에서 읽은 목록(바로 든 파일과 하위 폴더 이름)과 끝난
하위 폴더 안의 것만 남긴다. 디렉터리 하나의 이름은 그 디렉터리를 끝까지 읽은 뒤에 한 번에
넘긴다 - 반쯤 읽은 목록은 없다. 같은 체크포인트를 다시 재면(프로세스가 죽은 밤) 같은 조각
파일을 새로 쓴다. 계정 루트 바로 아래(체크포인트들의 이름과 루트에 든 파일)는 바퀴를 끝낼 때
한 번 읽는다 (`root_lines`).

## 한계 (화면에도 그대로)

목록은 그 계정을 마지막으로 끝까지 잰 때의 것이다 - 며칠 묵을 수 있다. 화면은 찾은 것이
아직 있는지 lstat 으로 본다 (`path_actions.PathTable` 의 주인 칸, 없으면 '없음').
켠 바퀴의 처음 체크포인트들이 이미 끝났으면 그 바퀴의 목록은 일부다 (`partial`).
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
import shutil
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Callable, Iterable, List, Optional, Set

from . import snapshots

logger = logging.getLogger(__name__)

NAMES_DIR = "names"
# 예전 색인 DB (2026-11-20 까지) - 이제 쓰지 않는다. 데이터 폴더 창이 남은 크기만 보인다.
LEGACY_DB = "search_index.db"
# 켠 바퀴의 처음 체크포인트들이 이미 끝난 뒤에 모으기 시작했다는 표시 (조각 폴더 안).
PARTIAL_MARK = "PARTIAL"
# 경로는 첫 부분이 같아 잘 줄어든다 - 빠른 쪽으로 (밤 순회의 CPU 를 아낀다).
COMPRESS_LEVEL = 3
# 찾을 때 한 번에 푸는 양 - 줄을 하나씩 보지 않고 덩어리에서 바로 찾는다.
SEARCH_BLOCK = 4 * 1024 * 1024
ENCODING = "utf-8"
ERRORS = "surrogateescape"   # 이름이 UTF-8 이 아니어도 바이트 그대로 오간다
NEWLINE = "\n"
# 파일 이름에 줄바꿈이 들 수 있다 - 이름에 절대 못 드는 NUL 로 바꿔 적는다.
NUL = "\0"


def names_dir(data_dir: Path) -> Path:
    return Path(data_dir) / NAMES_DIR


def legacy_db_path(data_dir: Path) -> Path:
    return Path(data_dir) / LEGACY_DB


def _safe(account_id: str) -> str:
    # 점은 뺀다 - 파일 이름에서 계정 몫을 첫 점까지로 읽는다 (`prune`).
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(account_id)) or "_"


def list_path(data_dir: Path, account_id: str) -> Path:
    return names_dir(data_dir) / f"{_safe(account_id)}.gz"


def manifest_path(data_dir: Path, account_id: str) -> Path:
    return names_dir(data_dir) / f"{_safe(account_id)}.json"


def chunk_dir(data_dir: Path, account_id: str, generation: int) -> Path:
    return names_dir(data_dir) / f"{_safe(account_id)}.g{int(generation)}"


# -- 한 줄 ------------------------------------------------------------------

def slashed(path: str) -> str:
    """경로 구분자를 '/' 로 (실기는 리눅스라 그대로 - 윈도우 개발 PC 의 시험용)."""

    return path.replace(os.sep, "/") if os.sep != "/" else path


def line(path: str, is_dir: bool) -> str:
    """목록의 한 줄 (글). 폴더는 '/' 로 끝난다."""

    path = slashed(path)
    if NEWLINE in path:
        path = path.replace(NEWLINE, NUL)
    return path + ("/" + NEWLINE if is_dir else NEWLINE)


def decode(raw: bytes) -> "tuple[str, bool]":
    """목록의 한 줄(줄바꿈 없이) -> `(경로, 폴더인가)`."""

    text = raw.decode(ENCODING, ERRORS)
    is_dir = text.endswith("/") and len(text) > 1
    if is_dir:
        text = text[:-1]
    return text.replace(NUL, NEWLINE), is_dir


# -- 쓰기: 체크포인트 하나의 조각 -----------------------------------------------

class Chunk:
    """체크포인트 하나가 남기는 이름 (`walker` 의 작업자 여럿이 함께 쓴다).

    처음 쓸 때 임시 파일을 연다. `finish` 가 닫고 제 이름으로 바꾼다 - 그 전에는 합치기가
    보지 않는다. 같은 체크포인트를 다시 재면 같은 이름을 새로 쓴다."""

    def __init__(self, folder: Path, name: str):
        self.folder = Path(folder)
        self.final = self.folder / f"{name}.gz"
        self._tmp = self.folder / f".{name}.{os.getpid()}.tmp"
        self._lock = Lock()
        self._raw = None
        self._gz = None
        self.lines = 0

    def write(self, lines: List[str]) -> None:
        """디렉터리 하나를 끝까지 읽은 뒤의 이름들 (`line` 으로 만든 것)."""

        if not lines:
            return
        data = "".join(lines).encode(ENCODING, ERRORS)
        with self._lock:
            if self._gz is None:
                self.folder.mkdir(parents=True, exist_ok=True)
                self._raw = open(self._tmp, "wb")
                self._gz = gzip.GzipFile(fileobj=self._raw, mode="wb",
                                         compresslevel=COMPRESS_LEVEL, mtime=0)
            self._gz.write(data)
            self.lines += len(lines)

    def _close(self) -> None:
        with self._lock:
            if self._gz is not None:
                try:
                    self._gz.close()
                finally:
                    self._raw.close()
                self._gz = self._raw = None

    def finish(self, keep: Optional[Callable[[bytes], bool]] = None) -> int:
        """닫고 제 이름으로. `keep` 이 있으면 그 줄만 남긴다. 남긴 줄 수.

        이름이 하나도 없으면 예전 조각도 지운다 (다시 쟀는데 비었다)."""

        self._close()
        if self.lines == 0 or not self._tmp.exists():
            self._drop(self.final)
            return 0
        if keep is not None:
            kept = 0
            filtered = self._tmp.with_name(self._tmp.name + ".kept")
            with gzip.open(self._tmp, "rb") as source, open(filtered, "wb") as raw, \
                    gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=COMPRESS_LEVEL,
                                  mtime=0) as out:
                for raw_line in source:
                    if keep(raw_line):
                        out.write(raw_line)
                        kept += 1
            os.replace(filtered, self._tmp)
            self.lines = kept
            if kept == 0:
                self._drop(self._tmp)
                self._drop(self.final)
                return 0
        os.replace(self._tmp, self.final)
        return self.lines

    def discard(self) -> None:
        self._close()
        self._drop(self._tmp)

    @staticmethod
    def _drop(path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


class Collector:
    """한 계정의 한 바퀴 동안 체크포인트마다 조각을 내준다."""

    def __init__(self, data_dir: Path, account_id: str, generation: int, late: bool = False):
        self.folder = chunk_dir(data_dir, account_id, generation)
        started = self.folder.is_dir()
        self.folder.mkdir(parents=True, exist_ok=True)
        if late and not started:
            # 이 바퀴의 체크포인트가 이미 몇 끝난 뒤에 켰다 - 그것들의 이름은 없다.
            (self.folder / PARTIAL_MARK).write_text("", encoding="utf-8")

    def chunk(self, checkpoint_id) -> Chunk:
        return Chunk(self.folder, str(checkpoint_id))


def keep_after_timeout(root: str, finished: Iterable[str]) -> Callable[[bytes], bool]:
    """끊긴 체크포인트에서 남길 줄 - 루트 자리에서 읽은 것과 끝난 바로 아래 폴더 안의 것.

    `finished` 는 끝난 폴더들의 경로 (`WalkOutcome.entries`). 끝나지 못한 바로 아래 폴더
    안의 것은 새 체크포인트가 다시 잰다 - 여기서 남기면 두 번 적힌다."""

    prefix = (slashed(root).rstrip("/") + "/").encode(ENCODING, ERRORS)
    done: Set[bytes] = {slashed(path).rstrip("/").encode(ENCODING, ERRORS) for path in finished}

    def keep(raw_line: bytes) -> bool:
        if not raw_line.startswith(prefix):
            return False
        rest = raw_line[len(prefix):].rstrip(b"\n")
        if rest.endswith(b"/"):
            rest = rest[:-1]
        cut = rest.find(b"/")
        if cut < 0:
            return True
        return prefix + rest[:cut] in done

    return keep


def root_lines(account_path: str, exclude_names: Iterable[str] = ()) -> List[str]:
    """계정 루트 바로 아래 - 체크포인트들의 이름과 루트에 든 파일 (바퀴를 끝낼 때 한 번)."""

    excluded = set(exclude_names)
    found = []
    with os.scandir(account_path) as entries:
        for entry in entries:
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            # 스냅샷은 순회가 안 들어간다 - 이름도 남기지 않는다 (`snapshots`).
            if is_dir and (entry.name in excluded or snapshots.is_snapshot_dir(entry.name)):
                continue
            found.append(line(entry.path, is_dir))
    return found


# -- 바퀴 끝: 이어 붙이기 -------------------------------------------------------

def _chunk_order(path: Path):
    stem = path.name[:-3]
    return (0, int(stem), "") if stem.isdigit() else (1, 0, stem)


def _copy_counting(source, out) -> int:
    """gzip 바이트를 그대로 옮기며 줄 수를 센다 (풀어서 세기만 한다)."""

    lines = 0
    inflate = zlib.decompressobj(31)
    while True:
        block = source.read(1024 * 1024)
        if not block:
            break
        out.write(block)
        pending = block
        while pending:
            lines += inflate.decompress(pending).count(b"\n")
            if inflate.eof:
                pending = inflate.unused_data
                inflate = zlib.decompressobj(31)
            else:
                pending = b""
    return lines


def _write_json(path: Path, value: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def merge(data_dir: Path, account_id: str, generation: int, account_path: str,
          finished_at: str, exclude_names: Iterable[str] = ()) -> Optional[dict]:
    """끝난 바퀴의 조각을 하나로 잇고 머리를 쓴다. 이 바퀴에 모은 것이 없으면 None.

    옛 목록은 새 목록이 다 써진 뒤에 바꿔 끼운다 (`os.replace`) - 찾는 중인 사람은 옛것을
    끝까지 읽는다. 이 바퀴와 그 전 바퀴의 조각 폴더는 지운다 (이 도구가 만든 것만)."""

    folder = chunk_dir(data_dir, account_id, generation)
    if not folder.is_dir():
        return None
    started = time.monotonic()
    target = list_path(data_dir, account_id)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    lines = 0
    with open(tmp, "wb") as out:
        top = root_lines(account_path, exclude_names)
        if top:
            out.write(gzip.compress("".join(top).encode(ENCODING, ERRORS),
                                    compresslevel=COMPRESS_LEVEL, mtime=0))
            lines += len(top)
        chunks = sorted((path for path in folder.glob("*.gz") if not path.name.startswith(".")),
                        key=_chunk_order)
        for chunk in chunks:
            with open(chunk, "rb") as source:
                lines += _copy_counting(source, out)
    os.replace(tmp, target)
    head = {
        "account_id": account_id,
        "generation": int(generation),
        "finished_at": finished_at,
        "lines": lines,
        "bytes": target.stat().st_size,
        "partial": (folder / PARTIAL_MARK).exists(),
        "chunks": len(chunks),
        "seconds": round(time.monotonic() - started, 1),
    }
    _write_json(manifest_path(data_dir, account_id), head)
    for old in names_dir(data_dir).glob(f"{_safe(account_id)}.g*"):
        try:
            number = int(old.name.rsplit(".g", 1)[1])
        except (IndexError, ValueError):
            continue
        if old.is_dir() and number <= int(generation):
            shutil.rmtree(old, ignore_errors=True)
    return head


def manifest(data_dir: Path, account_id: str) -> Optional[dict]:
    """그 계정 목록의 머리. 아직 없으면(또는 못 읽으면) None."""

    try:
        return json.loads(manifest_path(data_dir, account_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def collecting(data_dir: Path, account_id: str) -> bool:
    """지금 재는 바퀴의 조각을 모으는 중인가 (아직 끝나지 않은 바퀴)."""

    return any(path.is_dir() for path in names_dir(data_dir).glob(f"{_safe(account_id)}.g*"))


def prune(data_dir: Path, keep_ids: Iterable[str]) -> int:
    """`keep_ids` 밖의 계정 목록을 지운다 (계정을 뺐거나 이름 목록을 껐다). 지운 개수.

    `names/` 안의 이 도구가 만든 파일만 지운다."""

    folder = names_dir(data_dir)
    if not folder.is_dir():
        return 0
    keep = {_safe(account_id) for account_id in keep_ids}
    removed = 0
    for path in folder.iterdir():
        stem = path.name.lstrip(".").split(".", 1)[0]
        if stem in keep:
            continue
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                path.unlink()
            except OSError:
                continue
        removed += 1
    return removed


def total_bytes(data_dir: Path) -> int:
    folder = names_dir(data_dir)
    if not folder.is_dir():
        return 0
    total = 0
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            pass
    return total


# -- 찾기 --------------------------------------------------------------------

@dataclass
class Hit:
    account_id: str
    path: str
    is_dir: bool

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def folder(self) -> str:
        return self.path.rsplit("/", 1)[0] if "/" in self.path else ""


@dataclass
class Found:
    hits: List[Hit] = field(default_factory=list)
    truncated: bool = False      # `limit` 을 넘어 더 있다
    stopped: bool = False        # 도중에 멈췄다 (창을 닫음 등)
    searched: List[str] = field(default_factory=list)   # 목록을 훑은 계정
    missing: List[str] = field(default_factory=list)    # 아직 목록이 없는 계정
    lines: int = 0               # 훑은 줄 수 (머리의 줄 수 합)
    seconds: float = 0.0


def terms_of(query: str) -> List[bytes]:
    """띄어 쓴 낱말마다 - 모두 들어 있어야 찾은 것. 영문 대소문자는 가리지 않는다."""

    return [word.encode(ENCODING, ERRORS).lower() for word in query.split()]


def _matches(low_line: bytes, terms: List[bytes], whole_path: bool) -> bool:
    if whole_path:
        target = low_line
    else:
        bare = low_line[:-1] if low_line.endswith(b"/") else low_line
        target = bare[bare.rfind(b"/") + 1:]
    return all(term in target for term in terms)


def _search_file(path: Path, account_id: str, terms: List[bytes], whole_path: bool,
                 found: Found, limit: int, should_stop: Callable[[], bool],
                 max_raw: Optional[int] = None) -> bool:
    """한 계정의 목록을 훑는다. 더 볼 필요가 없으면(상한·멈춤) False.

    `max_raw` 는 빠르기 재기(`search_bench`)용 - 푼 크기로 그만큼 읽은 덩어리까지만 보고 끝낸다."""

    first = max(terms, key=len)
    tail = b""
    consumed = 0
    with gzip.open(path, "rb") as source:
        while True:
            if max_raw is not None and consumed >= max_raw:
                return True
            block = source.read(SEARCH_BLOCK)
            if not block:
                return True
            consumed += len(block)
            block = tail + block
            cut = block.rfind(b"\n") + 1
            if cut == 0:
                tail = block
                continue
            tail = block[cut:]
            block = block[:cut]
            low = block.lower()
            at = low.find(first)
            while at >= 0:
                start = low.rfind(b"\n", 0, at) + 1
                end = low.find(b"\n", at)
                if _matches(low[start:end], terms, whole_path):
                    if len(found.hits) >= limit:
                        found.truncated = True
                        return False
                    text, is_dir = decode(block[start:end])
                    found.hits.append(Hit(account_id, text, is_dir))
                at = low.find(first, end + 1)
            if should_stop():
                found.stopped = True
                return False


def search(data_dir: Path, account_ids: Iterable[str], query: str, limit: int = 500,
           whole_path: bool = False, should_stop: Optional[Callable[[], bool]] = None) -> Found:
    """계정들의 이름 목록에서 찾는다. 기본은 이름(마지막 부분)에서, `whole_path` 면 경로 전체.

    줄을 하나씩 보지 않고 푼 덩어리에서 가장 긴 낱말을 바로 찾은 뒤 그 줄만 따진다."""

    started = time.monotonic()
    found = Found()
    terms = terms_of(query)
    should_stop = should_stop or (lambda: False)
    if not terms:
        return found
    for account_id in account_ids:
        path = list_path(data_dir, account_id)
        if not path.exists():
            found.missing.append(account_id)
            continue
        found.searched.append(account_id)
        head = manifest(data_dir, account_id) or {}
        found.lines += int(head.get("lines") or 0)
        try:
            more = _search_file(path, account_id, terms, whole_path, found, limit, should_stop)
        except (OSError, EOFError, zlib.error):
            logger.warning("이름 목록을 읽지 못했습니다: %s", path, exc_info=True)
            continue
        if not more:
            break
    found.seconds = time.monotonic() - started
    return found


def local_time(stamp: Optional[str]) -> str:
    """머리의 끝난 때 (UTC ISO) -> 이 장비 시각 `MM/DD HH:MM`."""

    if not stamp:
        return ""
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return stamp
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%m/%d %H:%M")
