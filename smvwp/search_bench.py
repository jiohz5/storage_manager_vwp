"""이름 검색이 얼마나 걸리나 - 이미 훑어 둔 이름 목록(`names/<계정>.gz`)으로 재 본다 (2026-12-17).

사용자: "우리가 이미 모든 파일을 훑어 놨다는 가정하에 특정 파일 이름 규칙으로 찾는 것이 오래 걸리는
일일지 아니면 색인을 해 둬야 하는 행위일지".

## 지금 검색은 어떻게 도나

색인이 없다. 크기를 재는 밤 순회가 본 이름을 계정마다 gzip 글 파일 하나로 남기고 (`search_index`),
찾을 때는 그 파일을 처음부터 풀면서 낱말을 찾는다. 그래서

- 흔한 것(`.gds`)은 상한(500줄)에 금방 닿아 바로 끝난다.
- **드물거나 없는 것**은 모든 계정의 목록을 끝까지 푼다 - 걸리는 시간 = 전체 줄 수 / 초당 줄 수.

그러니 답은 '실기의 전체 줄 수' 와 '한 코어가 초당 몇 줄을 훑나' 둘에 달렸다. 이것이 그 둘을 잰다.

## 재는 것 (읽기만 - 스토리지는 안 건드리고 우리 데이터 폴더의 목록만, 한 코어)

- 목록: 계정마다 줄 수 · 압축 크기 (머리 json), 그 합.
- 가장 큰 목록의 앞 `SAMPLE_RAW_MB` (푼 크기)로
  1. 읽기만 - NFS 에서 압축 바이트를 읽는 빠르기
  2. 풀기만 - gzip 을 푸는 빠르기 (줄 수도 센다)
  3. 지금 검색 - 없는 낱말로 끝까지 훑는 경우 (`search_index._search_file` 그대로)
  4. 무늬 검색 - `*_final*.gds` 처럼 (가장 긴 글자 조각으로 후보 줄을 찾고 그 줄만 맞춰 본다).
     지금 검색 칸은 무늬를 안 받는다 - 넣으면 이만큼 든다는 값.
  5. 바깥 도구 - `gzip -dc | grep -F -i` (C 로 도는 것, 있으면)
- 예상: 전체 줄 / 초당 줄 = 한 코어로 끝까지 훑는 시간, 계정을 프로세스 `SPLIT` 개로 나누면.
- 모든 계정이면: 이름 목록은 계정마다 켜는 것이라 (`search_indexing`) 켠 계정만 있다. 크기 순회가
  센 계정마다의 파일 수(`detail_scan.db` 의 사람별 합, 읽기 전용)로 '모든 계정을 다 훑어 뒀다면'
  의 줄 수와 시간을 어림한다 (폴더 줄은 빠져 조금 적다).
- 판정: 끝까지 훑기가 `FAST_SECONDS` 안이면 색인 필요 없음, `SLOW_SECONDS` 안이면 나눠 돌리기 ·
  바깥 grep 으로 충분, 넘으면 색인을 권함.

`--full` 이면 예상이 아니라 실제로 모든 계정을 끝까지 훑어 잰다 (한 코어, 몇 분 걸릴 수 있음).

이름 목록이 하나도 없으면 (켠 계정이 없거나 아직 한 바퀴 전) 이 장비의 임시 폴더에 EDA 같은 가짜
목록(`SYNTHETIC_LINES` 줄)을 만들어 한 코어 빠르기를 재고, 끝나면 지운다 - 그래도 '모든 계정' 어림은
된다 (NFS 읽기 값만 빠진다, 코드에 `Y`).

## 넘겨받는 코드 (`SM Q…`, `smvwp_cli.py fb` 가 푼다)

    SM Q1217.1 L<만 줄>-<압축 MB>-<계정> R<읽기 MB/s>-<풀기 MB/s>-<검색 만 줄/s>-<무늬 만 줄/s>-<grep 만 줄/s>
               E<한 코어 초>-<나눠 초>-<가장 큰 계정 초> A<모든 계정 만 파일>-<계정>-<한 코어 초>-<나눠 초>
               U<서로 다른 이름 %> J<판정> [F<실제 끝까지 초>] [Y = 가짜 목록]

판정은 '모든 계정' 어림이 있으면 그것으로 한다 (사용자가 물은 것이 '모든 파일을 훑어 놨다면').
"""

from __future__ import annotations

import fnmatch
import gzip
import random
import re
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from . import search_index

SAMPLE_RAW_MB = 256
# 없는 낱말 - 끝까지 훑게 한다
NO_MATCH = "zq9xw_smvwp_no_such_name"
# 무늬 하나 (흔한 확장자 + 드문 조각) - 후보 줄이 많아 무늬 맞추기 값이 드러난다
PATTERN = "*_zq9x*.gds"
SPLIT = 8
FAST_SECONDS = 10.0
SLOW_SECONDS = 60.0
GREP_SECONDS = 120
SYNTHETIC_LINES = 1_500_000

VERDICT_FAST, VERDICT_SPLIT, VERDICT_INDEX, VERDICT_NONE = "a", "b", "c", "x"
VERDICT_TEXT = {
    VERDICT_FAST: "색인 필요 없음 - 없는 이름도 몇 초 안에 끝까지 훑는다",
    VERDICT_SPLIT: "지금 방식으로 견딤 - 계정을 프로세스로 나누거나 바깥 grep 으로 돌리면 몇 초",
    VERDICT_INDEX: "색인을 권함 - 끝까지 훑기가 1분을 넘는다 (나눠도 오래 걸리거나 코어를 많이 쓴다)",
    VERDICT_NONE: "모름 - 이름 목록이 아직 없다 (밤 스캔이 한 바퀴 끝난 계정부터 생긴다)",
}


@dataclass
class ListInfo:
    account_id: str
    path: Path
    lines: int
    gz_bytes: int


@dataclass
class Rate:
    """한 가지를 잰 값 - 읽은 양, 걸린 초, 훑은 줄."""

    bytes: int = 0
    seconds: float = 0.0
    lines: int = 0
    hits: int = 0
    error: str = ""

    @property
    def mb_per_s(self) -> Optional[float]:
        return self.bytes / 1e6 / self.seconds if self.seconds > 0 and self.bytes else None

    @property
    def lines_per_s(self) -> Optional[float]:
        return self.lines / self.seconds if self.seconds > 0 and self.lines else None


@dataclass
class Bench:
    lists: List[ListInfo] = field(default_factory=list)
    sample: Optional[ListInfo] = None
    read: Rate = field(default_factory=Rate)
    unzip: Rate = field(default_factory=Rate)
    search: Rate = field(default_factory=Rate)
    pattern: Rate = field(default_factory=Rate)
    grep: Rate = field(default_factory=Rate)
    full: Optional[Rate] = None
    # 크기 순회가 센 계정마다의 파일 수 `{계정: 파일 수}` - 이름 목록이 없는 계정까지
    all_files: dict = field(default_factory=dict)
    # 이름 목록이 없어 가짜 목록으로 잰 것인가
    synthetic: bool = False
    # 표본 앞부분에서 서로 다른 이름(경로 빼고)이 줄의 몇 % 인가 - 낮으면 '이름 사전' 색인이 크게 듣는다
    # (timing.rpt 가 run 폴더마다 있는 식). (다른 이름, 본 줄)
    unique: Optional[tuple] = None

    @property
    def total_lines(self) -> int:
        return sum(item.lines for item in self.lists)

    @property
    def total_gz(self) -> int:
        return sum(item.gz_bytes for item in self.lists)

    def one_core_seconds(self) -> Optional[float]:
        speed = self.search.lines_per_s
        return self.total_lines / speed if speed and self.lists else None

    def split_seconds(self, processes: int = SPLIT) -> Optional[float]:
        """계정을 프로세스 `processes` 개로 나눠 - 가장 큰 계정 하나보다 빨라지지는 않는다."""

        whole = self.one_core_seconds()
        biggest = self.biggest_seconds()
        if whole is None or biggest is None:
            return None
        return max(whole / max(1, processes), biggest)

    def biggest_seconds(self) -> Optional[float]:
        speed = self.search.lines_per_s
        if not speed or not self.lists:
            return None
        return max(item.lines for item in self.lists) / speed

    def all_lines(self) -> int:
        """모든 계정을 다 훑어 뒀다면의 줄 수 - 이름 목록이 있으면 그 줄, 없으면 크기 순회가 센 파일 수."""

        have = {item.account_id: item.lines for item in self.lists}
        return sum(have.get(account, files) for account, files in self.all_files.items()) + sum(
            lines for account, lines in have.items() if account not in self.all_files)

    def all_seconds(self) -> Optional[float]:
        speed = self.search.lines_per_s
        return self.all_lines() / speed if speed and self.all_files else None

    def all_split_seconds(self, processes: int = SPLIT) -> Optional[float]:
        speed = self.search.lines_per_s
        if not speed or not self.all_files:
            return None
        sizes = dict(self.all_files)
        sizes.update({item.account_id: item.lines for item in self.lists})
        return max(self.all_lines() / speed / max(1, processes), max(sizes.values()) / speed)

    def verdict(self) -> str:
        if self.all_files and self.all_seconds() is not None:
            # 사용자가 물은 것 - '모든 파일을 훑어 놨다면'
            return self._judge(self.all_seconds(), self.all_split_seconds())
        if not self.lists:
            return VERDICT_NONE
        estimate = self.one_core_seconds()
        whole = self.full.seconds if self.full is not None and self.full.seconds else estimate
        if whole is None:
            return VERDICT_NONE
        split = self.split_seconds()
        if split is not None and estimate and whole != estimate:
            split *= whole / estimate      # 실제로 끝까지 잰 것이 표본보다 느렸으면 (NFS 등) 그만큼
        return self._judge(whole, split)

    @staticmethod
    def _judge(whole: float, split: Optional[float]) -> str:
        if whole <= FAST_SECONDS:
            return VERDICT_FAST
        if whole <= SLOW_SECONDS or (split is not None and split <= FAST_SECONDS):
            return VERDICT_SPLIT
        return VERDICT_INDEX


# -- 재기 --------------------------------------------------------------------

def lists_of(data_dir: Path) -> List[ListInfo]:
    """끝난 이름 목록 - 머리(json)의 줄 수, 파일의 압축 크기. 큰 것부터."""

    folder = search_index.names_dir(data_dir)
    found = []
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob("*.gz")):
        if path.name.startswith("."):
            continue
        account_id = path.name[:-3]
        head = search_index.manifest(data_dir, account_id) or {}
        try:
            size = path.stat().st_size
        except OSError:
            continue
        found.append(ListInfo(account_id, path, int(head.get("lines") or 0), size))
    found.sort(key=lambda item: (-item.lines, -item.gz_bytes))
    return found


def files_per_account(data_dir: Path) -> dict:
    """크기 순회가 센 계정마다의 파일 수 - 세대마다 사람별 합을 더해 가장 큰 세대 (끝난 바퀴).

    `detail_scan.db` 를 읽기 전용으로 연다 (없으면 만들지 않고 빈 것). 못 읽으면 빈 것."""

    path = data_dir / "detail_scan.db"
    if not path.is_file():
        return {}
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            rows = conn.execute(
                "SELECT account_id, MAX(files) FROM (SELECT account_id, generation, SUM(file_count) AS files "
                "FROM baseline_owners GROUP BY account_id, generation) GROUP BY account_id").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {str(account): int(files or 0) for account, files in rows if files}


def _read_only(path: Path, max_gz: int) -> Rate:
    rate = Rate()
    started = time.perf_counter()
    with open(path, "rb") as source:
        while rate.bytes < max_gz:
            block = source.read(1024 * 1024)
            if not block:
                break
            rate.bytes += len(block)
    rate.seconds = time.perf_counter() - started
    return rate


def _unzip_only(path: Path, max_raw: int) -> Rate:
    """`search_index._search_file` 과 같은 덩어리로 풀어 - 같은 곳에서 멈춘다 (줄 수를 맞추려고)."""

    rate = Rate()
    started = time.perf_counter()
    with gzip.open(path, "rb") as source:
        while rate.bytes < max_raw:
            block = source.read(search_index.SEARCH_BLOCK)
            if not block:
                break
            rate.bytes += len(block)
            rate.lines += block.count(b"\n")
    rate.seconds = time.perf_counter() - started
    return rate


UNIQUE_RAW_MB = 64


def unique_names(path: Path, max_raw: int = UNIQUE_RAW_MB * 1024 * 1024) -> tuple:
    """앞 `max_raw` (푼 크기)의 줄에서 서로 다른 이름 수 - (다른 이름, 본 줄)."""

    names = set()
    seen = 0
    tail = b""
    consumed = 0
    with gzip.open(path, "rb") as source:
        while consumed < max_raw:
            block = source.read(search_index.SEARCH_BLOCK)
            if not block:
                break
            consumed += len(block)
            block = tail + block
            cut = block.rfind(b"\n") + 1
            tail, block = block[cut:], block[:cut]
            for line in block.split(b"\n")[:-1]:
                bare = line[:-1] if line.endswith(b"/") else line
                names.add(bare[bare.rfind(b"/") + 1:])
                seen += 1
    return len(names), seen


def _search_now(path: Path, max_raw: int, lines: int, raw: int) -> Rate:
    found = search_index.Found()
    started = time.perf_counter()
    search_index._search_file(path, "bench", search_index.terms_of(NO_MATCH), False, found,
                              500, lambda: False, max_raw=max_raw)
    return Rate(raw, time.perf_counter() - started, lines, len(found.hits))


def pattern_matcher(pattern: str):
    """무늬 -> (후보를 찾을 가장 긴 글자 조각, 이름을 맞춰 볼 정규식). 대소문자는 가리지 않는다."""

    low = pattern.lower()
    pieces = [piece for piece in re.split(r"[*?\[\]]", low) if piece]
    first = max(pieces, key=len).encode(search_index.ENCODING, search_index.ERRORS) if pieces else b""
    return first, re.compile(fnmatch.translate(low))


def _pattern(path: Path, max_raw: int, lines: int, pattern: str = PATTERN) -> Rate:
    """무늬 검색 - 가장 긴 글자 조각으로 후보 줄을 찾고, 그 줄의 이름만 무늬에 맞춰 본다."""

    first, rule = pattern_matcher(pattern)
    rate = Rate(lines=lines)
    started = time.perf_counter()
    tail = b""
    with gzip.open(path, "rb") as source:
        while rate.bytes < max_raw:
            block = source.read(search_index.SEARCH_BLOCK)
            if not block:
                break
            rate.bytes += len(block)
            block = tail + block
            cut = block.rfind(b"\n") + 1
            tail, block = block[cut:], block[:cut]
            low = block.lower()
            at = low.find(first) if first else 0
            while at >= 0 and at < len(low):
                start = low.rfind(b"\n", 0, at) + 1
                end = low.find(b"\n", at)
                if end < 0:
                    break
                line = low[start:end]
                bare = line[:-1] if line.endswith(b"/") else line
                name = bare[bare.rfind(b"/") + 1:].decode(search_index.ENCODING, "replace")
                if rule.match(name):
                    rate.hits += 1
                at = low.find(first, end + 1) if first else end + 1
    rate.seconds = time.perf_counter() - started
    return rate


def _grep(path: Path, lines: int, run: Callable = subprocess.run, which: Callable = shutil.which) -> Rate:
    """`gzip -dc 목록 | head -n 줄 | grep -c -F -i 없는낱말` - C 로 도는 바깥 도구의 빠르기."""

    if not all(which(tool) for tool in ("sh", "gzip", "head", "grep")) or not lines:
        return Rate(error="gzip · grep 없음")
    command = (f"gzip -dc {shlex.quote(str(path))} | head -n {int(lines)} | "
               f"grep -c -F -i {shlex.quote(NO_MATCH)}")
    started = time.perf_counter()
    try:
        done = run(["sh", "-c", command], capture_output=True, timeout=GREP_SECONDS, check=False)
    except subprocess.TimeoutExpired:
        return Rate(error=f"{GREP_SECONDS}초 넘김")
    except OSError as exc:
        return Rate(error=str(exc))
    seconds = time.perf_counter() - started
    # grep -c 는 못 찾으면 '0' 을 찍고 1 로 끝난다 - 숫자가 안 나오면 도중에 죽은 것 (빨리 끝나 보여도 무효)
    said = (done.stdout or b"").decode("ascii", "replace").strip()
    if done.returncode not in (0, 1) or not said.isdigit():
        return Rate(error=f"grep 이 끝까지 못 감 (끝 코드 {done.returncode})")
    return Rate(0, seconds, lines, int(said))


def write_synthetic(path: Path, lines: int = SYNTHETIC_LINES, seed: int = 7) -> ListInfo:
    """EDA 같은 가짜 이름 목록 - 과제 / 사람 / 블록 / run 폴더 / 단계 / 결과 파일 (`search_index` 와 같은 꼴)."""

    pick = random.Random(seed)
    blocks = ["cpu_core", "ddr_phy", "pcie_ctrl", "usb3", "gpu_sh", "noc", "sram_wrap", "pll_top"]
    stages = ["syn", "pnr", "sta", "drc", "lvs", "sim", "pex", "fill"]
    files = ["timing.rpt", "area.rpt", "power.rpt", "run.log", "cmd.tcl", "netlist.v", "top.def", "top.gds",
             "top.oas", "spef.gz", "drc.err", "lvs.rep", "waves.fsdb", "cov.ucdb", "design.sdc", "stdout.txt"]
    written = 0
    with gzip.open(path, "wb", compresslevel=search_index.COMPRESS_LEVEL) as out:
        while written < lines:
            batch = []
            for _ in range(2000):
                block = pick.choice(blocks)
                base = (f"/proj/soc/user{pick.randrange(80):03d}/{block}/work/"
                        f"run_{pick.randrange(1, 400):04d}_{pick.choice(('base', 'eco', 'try', 'final'))}")
                stage = pick.choice(stages)
                batch.append(f"{base}/{stage}/\n")
                for _ in range(pick.randint(3, 12)):
                    name = pick.choice(files)
                    if pick.random() < 0.5:
                        name = f"{block}_{stage}_{pick.randrange(10000):04d}_{name}"
                    batch.append(f"{base}/{stage}/outputs/{name}\n")
            batch = batch[:max(0, lines - written)]
            out.write("".join(batch).encode(search_index.ENCODING, search_index.ERRORS))
            written += len(batch)
    return ListInfo("(가짜 목록)", path, written, path.stat().st_size)


def run(data_dir: Path, sample_mb: int = SAMPLE_RAW_MB, full: bool = False,
        say: Callable[[str], None] = lambda line: None, synthetic_lines: int = SYNTHETIC_LINES) -> Bench:
    bench = Bench(lists=lists_of(data_dir), all_files=files_per_account(data_dir))
    if bench.lists:
        _measure(bench, bench.lists[0], sample_mb, say)
    elif bench.all_files:
        # 이름 목록이 없다 - 이 장비의 임시 폴더에 가짜 목록을 만들어 한 코어 빠르기만 잰다
        with tempfile.TemporaryDirectory(prefix="smvwp-bench-") as folder:
            say(f"이름 목록이 없어 가짜 목록 {synthetic_lines:,}줄을 임시 폴더에 만듭니다")
            sample = write_synthetic(Path(folder) / "names.gz", synthetic_lines)
            bench.synthetic = True
            _measure(bench, sample, sample_mb, say)
            bench.read = Rate(error="가짜 목록 - 로컬 임시 폴더")
        return bench
    else:
        return bench
    if full:
        say(f"끝까지: 계정 {len(bench.lists)}개 {bench.total_lines:,}줄")
        started = time.perf_counter()
        found = search_index.search(data_dir, [item.account_id for item in bench.lists], NO_MATCH)
        bench.full = Rate(0, time.perf_counter() - started, bench.total_lines, len(found.hits))
    return bench


def _measure(bench: Bench, sample: ListInfo, sample_mb: int, say: Callable[[str], None]) -> None:
    bench.sample = sample
    max_raw = sample_mb * 1024 * 1024
    say(f"표본: {sample.account_id} ({sample.lines:,}줄 · 압축 {sample.gz_bytes / 1e6:.0f}MB) 앞 {sample_mb}MB")
    # 읽기만 먼저 - 그 뒤의 풀기 · 검색은 운영체제 캐시에서 읽으니 순수한 CPU 값이 된다
    bench.read = _read_only(sample.path, max_raw)
    say(f"읽기만 {bench.read.seconds:.1f}초")
    bench.unzip = _unzip_only(sample.path, max_raw)
    say(f"풀기만 {bench.unzip.seconds:.1f}초")
    bench.search = _search_now(sample.path, max_raw, bench.unzip.lines, bench.unzip.bytes)
    say(f"지금 검색 {bench.search.seconds:.1f}초")
    bench.pattern = _pattern(sample.path, max_raw, bench.unzip.lines)
    say(f"무늬 검색 {bench.pattern.seconds:.1f}초")
    bench.grep = _grep(sample.path, bench.unzip.lines)
    bench.unique = unique_names(sample.path, min(max_raw, UNIQUE_RAW_MB * 1024 * 1024))


# -- 보이기 · 코드 -----------------------------------------------------------

def _n(value, digits: int = 0) -> str:
    if value is None:
        return "x"
    text = f"{value:.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _wan(value) -> str:
    """줄 · 줄/s -> 만 단위."""

    return "x" if value is None else _n(value / 1e4, 0 if value >= 1e5 else 1)


def unique_share(bench: Bench) -> Optional[float]:
    if not bench.unique or not bench.unique[1]:
        return None
    share = 100.0 * bench.unique[0] / bench.unique[1]
    return round(share, 1 if share < 10 else 0)


def code_line(bench: Bench, version_code: Optional[str] = None) -> str:
    if version_code is None:
        from . import feedback

        version_code = feedback.version_code()
    parts = [f"SM Q{version_code}",
             f"L{_wan(bench.total_lines)}-{_n(bench.total_gz / 1e6)}-{len(bench.lists)}",
             "R" + "-".join([_n(bench.read.mb_per_s), _n(bench.unzip.mb_per_s), _wan(bench.search.lines_per_s),
                             _wan(bench.pattern.lines_per_s), _wan(bench.grep.lines_per_s)]),
             "E" + "-".join([_n(bench.one_core_seconds(), 1), _n(bench.split_seconds(), 1),
                             _n(bench.biggest_seconds(), 1)]),
             "A" + "-".join([_wan(bench.all_lines() if bench.all_files else None), str(len(bench.all_files)),
                             _n(bench.all_seconds(), 1), _n(bench.all_split_seconds(), 1)]),
             f"U{_n(unique_share(bench), 1)}",
             f"J{bench.verdict()}"]
    if bench.full is not None:
        parts.append(f"F{_n(bench.full.seconds, 1)}")
    if bench.synthetic:
        parts.append("Y")
    return " ".join(parts)


def report_lines(bench: Bench) -> List[str]:
    if bench.sample is None:
        return [VERDICT_TEXT[VERDICT_NONE] + " · 크기 순회가 센 파일 수도 없다"]
    if bench.synthetic:
        out = ["이름 목록: 없음 - 이 장비의 임시 폴더에 만든 가짜 목록으로 한 코어 빠르기만 잼"]
    else:
        out = [f"이름 목록: 계정 {len(bench.lists)}개 · {bench.total_lines:,}줄 · 압축 {bench.total_gz / 1e6:,.0f}MB"]
    for item in bench.lists[:5]:
        out.append(f"  {item.account_id}: {item.lines:,}줄 · {item.gz_bytes / 1e6:,.0f}MB")
    if len(bench.lists) > 5:
        out.append(f"  … 그 밖에 {len(bench.lists) - 5}개")
    out.append("")
    out.append(f"한 코어 빠르기 (표본 {bench.sample.account_id} 앞 {bench.unzip.bytes / 1e6:,.0f}MB · "
               f"{bench.unzip.lines:,}줄):")

    def speed(label: str, rate: Rate, lines: bool = True) -> str:
        if rate.error:
            return f"  {label}: {rate.error}"
        mb = f"{rate.mb_per_s:,.0f}MB/s" if rate.mb_per_s else ""
        per = f"초당 {rate.lines_per_s / 1e4:,.0f}만 줄" if lines and rate.lines_per_s else ""
        return f"  {label}: {rate.seconds:.1f}초  " + " · ".join(part for part in (per, mb) if part)

    out.append(speed("NFS 에서 읽기만 (압축)", bench.read, lines=False))
    out.append(speed("풀기만", bench.unzip))
    out.append(speed("지금 검색 (없는 이름 - 끝까지)", bench.search))
    out.append(speed(f"무늬 검색 ({PATTERN})", bench.pattern))
    out.append(speed("바깥 도구 gzip -dc | grep -F -i", bench.grep))
    out.append("")
    whole, split, biggest = bench.one_core_seconds(), bench.split_seconds(), bench.biggest_seconds()
    if bench.lists:
        out.append(f"없는 이름을 이름 목록이 있는 계정에서 끝까지 찾기 (예상): 한 코어 {_n(whole, 1)}초 · "
                   f"프로세스 {SPLIT}개로 나눠 {_n(split, 1)}초 (가장 큰 계정 하나 {_n(biggest, 1)}초)")
    if bench.grep.lines_per_s and bench.search.lines_per_s:
        lines = bench.all_lines() if bench.all_files else bench.total_lines
        out.append(f"  바깥 grep 으로 돌리면 한 코어 {_n(lines / bench.grep.lines_per_s, 1)}초")
    if bench.full is not None:
        out.append(f"실제로 끝까지 훑음: {bench.full.seconds:.1f}초 ({bench.total_lines:,}줄)")
    if bench.all_files:
        out.append(f"모든 계정을 다 훑어 뒀다면 (크기 순회가 센 파일 · 계정 {len(bench.all_files)}개 · "
                   f"{bench.all_lines():,}줄): 한 코어 {_n(bench.all_seconds(), 1)}초 · "
                   f"프로세스 {SPLIT}개로 나눠 {_n(bench.all_split_seconds(), 1)}초")
    share = unique_share(bench)
    if share is not None:
        out.append(f"서로 다른 이름: 줄의 {share:g}% (표본 {bench.unique[1]:,}줄에 {bench.unique[0]:,}개) - "
                   + ("이름 사전 색인이면 그만큼만 훑으면 된다" if share <= 30 else "이름이 거의 다 달라 사전 색인 이득이 적다"))
    out.append(f"판정: {VERDICT_TEXT[bench.verdict()]}")
    return out


# -- 코드 풀기 (`feedback.decode`) -------------------------------------------

_HEAD = re.compile(r"(?<![A-Za-z0-9])Q\d{4}\.\d+(?![\d.])", re.IGNORECASE)


def is_code(text: str) -> bool:
    return bool(_HEAD.search(text))


def decode_code(text: str) -> List[str]:
    out = []
    head = _HEAD.search(text)
    out.append(f"{head.group(0)}: 이름 검색 빠르기 (search-bench) - 판 20xx.{head.group(0)[1:3]}."
               f"{head.group(0)[3:]}")
    fields = {token[0].upper(): token[1:] for token in text[head.end():].split() if token[:1].isalpha()}

    def parts(key: str, count: int) -> Sequence[str]:
        values = fields.get(key, "").split("-")
        return values + ["x"] * (count - len(values))

    def unit(value: str, suffix: str) -> str:
        return "모름" if value.lower() in ("x", "") else f"{value}{suffix}"

    if "L" in fields:
        lines, gz, accounts = parts("L", 3)[:3]
        out.append(f"L 이름 목록: 계정 {accounts}개 · {unit(lines, '만 줄')} · 압축 {unit(gz, 'MB')}")
    if "R" in fields:
        read, unzip, search, pattern, grep = parts("R", 5)[:5]
        out.append(f"R 한 코어 빠르기: NFS 읽기 {unit(read, 'MB/s')} · 풀기 {unit(unzip, 'MB/s')} · "
                   f"지금 검색 초당 {unit(search, '만 줄')} · 무늬 초당 {unit(pattern, '만 줄')} · "
                   f"바깥 grep 초당 {unit(grep, '만 줄')}")
    if "E" in fields:
        whole, split, biggest = parts("E", 3)[:3]
        out.append(f"E 없는 이름 끝까지 (예상): 한 코어 {unit(whole, '초')} · 프로세스 {SPLIT}개 "
                   f"{unit(split, '초')} · 가장 큰 계정 {unit(biggest, '초')}")
    if "A" in fields:
        lines, accounts, whole, split = parts("A", 4)[:4]
        out.append(f"A 모든 계정을 다 훑어 뒀다면: 계정 {accounts}개 · {unit(lines, '만 파일')} · 한 코어 "
                   f"{unit(whole, '초')} · 프로세스 {SPLIT}개 {unit(split, '초')}")
    if "U" in fields:
        out.append(f"U 서로 다른 이름: 줄의 {unit(fields['U'], '%')} (낮을수록 '이름 사전' 색인이 크게 듣는다)")
    if "J" in fields:
        out.append(f"J 판정: {VERDICT_TEXT.get(fields['J'].lower(), fields['J'])}")
    if "F" in fields:
        out.append(f"F 실제로 끝까지: {unit(fields['F'], '초')}")
    if "Y" in fields:
        out.append("Y 이름 목록이 없어 그 장비 임시 폴더의 가짜 목록으로 잼 (NFS 읽기 값 없음)")
    return out
