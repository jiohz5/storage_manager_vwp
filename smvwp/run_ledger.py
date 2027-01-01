"""run 대장 - run 하나에 한 줄, 지워도 그 줄은 남는다 (Qt 없음).

## 왜 (2027-01-02)

스캔은 밤마다 과제 폴더를 모두 지나가지만 DB 에는 두 바퀴만 남는다 - 정리를 잘할수록 '그 과제가 언제 돌았고, 얼마나 컸고,
검증을 몇 번 했나' 도 함께 사라졌다. 그래서 바퀴가 끝날 때마다 run 마다의 사실 몇 가지를 따로 적어 둔다.

## 무엇을

처음 본 날 · 마지막으로 본 날 · 없어진 날, 크기(지금 · 가장 컸을 때 · 달라진 날마다), 파일 수, 검증 로그가 있던 날, 단계 폴더.
모두 바퀴가 이미 남긴 줄에서 고른다 - **저장소에 새로 묻지 않는다.** 누가 일했는지는 적지 않는다.

## 어디에

데이터 폴더의 `ledger/<계정 id>.json`. DB 표가 아니라 계정마다 파일 하나다 - NFS 위 DB 에 오래 쌓이는 표를 더 두면 잠김이
늘고, 이 기록은 바퀴 끝에 한 번 쓰고 화면이 한 번 읽을 뿐이다. 깨졌거나 모르는 꼴이면 덮어쓰지 않고 옆으로 치운다.

## 아는 것만

- 대장을 시작할 때 이미 있던 run 은 처음 본 날이 시작한 날이 아니다 (`known_start` 거짓).
- 이번 바퀴에 안 보이는 run 은 그 자리를 **열어 봤을 때만** 지워진 것으로 적는다 (`task_runs.surely_absent`). 못 열어 봤으면
  마지막으로 본 날에 그대로 둔다.
- 계정을 가로지르는 셈은 없다."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from . import atomic, formatting, verify_files, workflow

logger = logging.getLogger(__name__)

FOLDER = "ledger"
FORMAT = 1
# 한 계정에 남기는 run 수 - 넘으면 없어진 지 오래된 것부터 잊는다. 한 줄이 300바이트쯤이라 1.5 MB 안쪽.
KEEP_RUNS = 5000
# run 하나에 남기는 크기 · 검증 날의 수 - 넘으면 가운데를 솎지 않고 오래된 것부터 뺀다 (처음 크기는 늘 남는다).
KEEP_POINTS = 60


@dataclass
class Seen:
    """이번 바퀴에서 본 run 하나."""

    path: str
    kb: int
    files: Optional[int] = None
    newest: Optional[float] = None
    checks: Dict[str, List[str]] = field(default_factory=dict)      # 종류 -> 로그가 있던 날들
    stages: List[str] = field(default_factory=list)


def path_for(data_dir: Path, account_id: str) -> Path:
    # 계정 id 는 우리가 만든 것이지만 설정 파일을 손으로 고쳤을 수 있다 - 폴더 밖으로 나가지 않게.
    safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in account_id)
    return Path(data_dir) / FOLDER / f"{safe}.json"


def empty() -> dict:
    return {"format": FORMAT, "since": None, "passes": 0, "runs": {}}


def load(data_dir: Path, account_id: str) -> Optional[dict]:
    """대장. 아직 없으면 None, 못 읽거나 모르는 꼴이면 `ValueError` · `OSError`."""

    try:
        text = path_for(data_dir, account_id).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    ledger = json.loads(text)
    if not isinstance(ledger, dict) or ledger.get("format") != FORMAT or not isinstance(ledger.get("runs"), dict):
        raise ValueError("모르는 꼴의 대장")
    return ledger


def merge(ledger: dict, day: str, seen: Iterable[Seen], gone: Iterable[str] = ()) -> dict:
    """한 바퀴를 대장에 더한다 (`day` 는 이 장비 날짜 `YYYY-MM-DD`). `gone` 은 정말 없어진 run 들."""

    runs, first_pass = ledger["runs"], ledger["since"] is None
    if first_pass:
        ledger["since"] = day
    ledger["passes"] += 1
    for item in seen:
        row = runs.get(item.path)
        if row is None:
            row = runs[item.path] = {
                "first": day, "known_start": not first_pass, "peak": item.kb, "peak_at": day, "sizes": [], "checks": {},
                "stages": []}
        row.update(last=day, gone=None, kb=item.kb, files=item.files, newest=item.newest)
        if item.kb > row["peak"]:
            row["peak"], row["peak_at"] = item.kb, day
        sizes = row["sizes"]
        if sizes and sizes[-1][0] == day:
            sizes[-1][1] = item.kb
        elif not sizes or sizes[-1][1] != item.kb:
            sizes.append([day, item.kb])
        if len(sizes) > KEEP_POINTS:
            del sizes[1:len(sizes) - KEEP_POINTS + 1]
        for kind, days in item.checks.items():
            row["checks"][kind] = sorted(set(row["checks"].get(kind, ())) | set(days))[-KEEP_POINTS:]
        row["stages"] = [name for name in workflow.stage_names() if name in item.stages or name in row["stages"]]
    for path in gone:
        row = runs.get(path)
        if row is not None and not row["gone"]:
            row["gone"] = day
    if len(runs) > KEEP_RUNS:
        # 있는 것은 잊지 않는다
        old = sorted((path for path, row in runs.items() if row["gone"]), key=lambda path: runs[path]["gone"])
        for path in old[:len(runs) - KEEP_RUNS]:
            del runs[path]
    return ledger


def collect(conn, account_id: str, generation: int, account_path: str, known: Iterable[str] = ()
            ) -> Tuple[List[Seen], List[str]]:
    """끝낸 바퀴에서 `(본 run 들, 대장에는 있는데 없어진 run 들)`. 우리 DB 만 읽는다."""

    from .scan_store import laps, task_runs

    rows = task_runs.run_rows(conn, account_id, generation, account_path)
    checks: Dict[str, Dict[str, set]] = {}
    for path, kind, stamp in conn.execute(
            "SELECT path, kind, mtime FROM baseline_verify_files WHERE account_id = ? AND generation = ? AND role = ?",
            (account_id, generation, verify_files.ROLE_LOG)):
        run = _run_above(path, rows)
        if run:
            checks.setdefault(run, {}).setdefault(kind, set()).add(_day_of(stamp))
    wanted = {f"{path}/{name}": (path, name) for path in rows for name in workflow.stage_names()}
    stages: Dict[str, List[str]] = {}
    for found in laps.at(conn, account_id, generation, wanted, "path"):
        path, name = wanted[found]
        stages.setdefault(path, []).append(name)
    seen = [Seen(path, int(row["size_kb"] or 0), row["file_count"], row["newest_mtime"],
                 {kind: sorted(day for day in days if day) for kind, days in checks.get(path, {}).items()},
                 stages.get(path, []))
            for path, row in rows.items()]
    unseen = task_runs.unseen_roots(conn, account_id, generation)
    gone = [path for path in known if path not in rows
            and task_runs.surely_absent(conn, account_id, generation, path, account_path, unseen)]
    return seen, gone


def _run_above(path: str, runs) -> str:
    current = path
    while "/" in current:
        current = current.rsplit("/", 1)[0]
        if current in runs:
            return current
    return ""


def _day_of(stamp) -> str:
    try:
        return datetime.fromtimestamp(float(stamp)).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def record(conn, data_dir: Path, account_id: str, generation: int, account_path: str, finished: str) -> int:
    """끝낸 바퀴를 대장에 적는다 (`nightly_scan.finish_generation`). 적힌 run 수. `finished` 는 UTC ISO."""

    place = path_for(data_dir, account_id)
    try:
        ledger = load(data_dir, account_id)
    except ValueError:
        # 깨진 것을 덮어쓰면 지난 기록이 통째로 사라진다 - 옆에 두고 새로 시작한다 (데이터 폴더의 우리 파일)
        aside = place.with_name(f"{place.stem}.broken-{int(time.time())}.json")
        os.replace(place, aside)
        logger.warning("run 대장을 읽을 수 없어 옆에 두고 새로 시작합니다: %s", aside.name)
        ledger = None
    ledger = ledger or empty()
    there = [path for path, row in ledger["runs"].items() if not row["gone"]]
    seen, gone = collect(conn, account_id, generation, account_path, there)
    if not seen and not ledger["runs"]:
        return 0                            # run 이 없는 계정 - 파일을 만들지 않는다
    moment = formatting.to_local(finished)
    merge(ledger, moment.date().isoformat(), seen, gone)
    place.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(place, json.dumps(ledger, ensure_ascii=False, separators=(",", ":")) + "\n")
    return len(ledger["runs"])


# -- 화면 ------------------------------------------------------------------

@dataclass
class Line:
    """화면의 한 줄."""

    path: str
    first: date
    last: date                    # 마지막으로 본 날 (없어졌으면 없어진 날)
    known_start: bool
    gone: Optional[date]
    kb: int
    peak: int
    peak_at: date
    sizes: List[Tuple[date, int]]
    checks: Dict[str, List[date]]
    stages: List[str]

    @property
    def start(self) -> date:
        """일이 있던 첫 날 - 시작을 못 본 run 은 그 안의 가장 이른 검증 날이 더 이르면 그날."""

        days = [day for days in self.checks.values() for day in days]
        return min([self.first, *days]) if not self.known_start else self.first

    @property
    def last_check(self) -> Optional[date]:
        return max((day for days in self.checks.values() for day in days), default=None)


@dataclass
class View:
    since: date
    lines: List[Line]

    @property
    def there(self) -> List[Line]:
        return [line for line in self.lines if line.gone is None]

    @property
    def gone(self) -> List[Line]:
        return [line for line in self.lines if line.gone is not None]

    @property
    def span(self) -> Tuple[date, date]:
        return min(line.start for line in self.lines), max(line.last for line in self.lines)


def view(ledger: Optional[dict]) -> Optional[View]:
    """화면이 그릴 모양 - 새로 시작한 것부터. 적힌 것이 없으면 None."""

    if not ledger or not ledger["runs"]:
        return None
    day = date.fromisoformat
    lines = [Line(
        path, day(row["first"]), day(row["gone"] or row["last"]), bool(row["known_start"]),
        day(row["gone"]) if row["gone"] else None, int(row["kb"]), int(row["peak"]), day(row["peak_at"]),
        [(day(at), int(kb)) for at, kb in row["sizes"]],
        {kind: [day(at) for at in days] for kind, days in row["checks"].items()}, list(row["stages"]),
    ) for path, row in ledger["runs"].items()]
    lines.sort(key=lambda line: line.path)
    lines.sort(key=lambda line: line.start, reverse=True)
    return View(day(ledger["since"]), lines)
