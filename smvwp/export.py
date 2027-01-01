"""스캔 결과를 다른 도구가 읽을 글로 - CSV · JSON (`smvwp_cli.py export`, Qt 없음).

## 왜 (2027-01-02)

결과는 창과 보고서 글로만 나왔다. 엑셀로 한 번 더 보거나 사내 다른 도구에 넘기려면 화면을 베껴야 했다.

창과 같은 스냅샷(`scan_view.load`)을 그대로 적는다 - 저장소는 물론 스캔 DB 에도 새로 묻는 것이 없다. 계정마다 그 계정의
줄만 내고, 계정을 가로지르는 합계는 만들지 않는다 (2026-12-21 사용자 결정).

## 칸 이름은 약속이다

받아 가는 쪽이 이름으로 읽는다 - 칸을 더할 수는 있어도 이름이나 뜻을 바꾸지 않는다. 크기는 KB 정수, 때는 UTC ISO,
파일의 시각은 이 장비 시각의 ISO, 모르는 값은 빈칸(JSON 은 null)."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from . import scan_store

FORMATS = ("csv", "json")


class Table(NamedTuple):
    about: str                       # 도움말의 한 줄
    columns: Tuple[str, ...]         # `account` 다음의 칸
    rows: Callable[[object], Iterable[tuple]]


def _moment(stamp) -> Optional[str]:
    """파일의 시각(초) -> 이 장비 시각의 ISO."""

    if not stamp:
        return None
    try:
        return datetime.fromtimestamp(float(stamp)).astimezone().isoformat(timespec="seconds")
    except (ValueError, OverflowError, OSError):
        return None


def _accounts(entry) -> Iterable[tuple]:
    yield (entry.current_measured_kb, entry.previous_measured_kb, entry.measured_delta_kb, entry.current_files,
           entry.current_dirs, entry.last_completed_at, entry.failed_count)


def _runs(entry) -> Iterable[tuple]:
    for row in (entry.runs or {}).get("rows") or ():
        yield (row["path"], row["kb"], row["prev"], scan_store.run_change(row), row["note"] or "compared",
               row["files"], row["cold"], _moment(row["newest"]))


def _growth(entry) -> Iterable[tuple]:
    for row in entry.growth or ():
        before, now = row["previous_kb"], row["current_kb"]
        yield row["path"], now, before, None if before is None or now is None else now - before


def _files(entry) -> Iterable[tuple]:
    for path, size_kb, before, compared in entry.large_files or ():
        yield path, size_kb, before, bool(compared)


def _dirs(entry) -> Iterable[tuple]:
    for path, size_kb, count, before, compared in entry.large_dirs or ():
        yield path, size_kb, count, before, bool(compared)


def _owners(entry) -> Iterable[tuple]:
    for row in entry.owners or ():
        yield row["name"], row["uid"], row["size_kb"], row["file_count"], row.get("previous_kb")


def _verify(entry) -> Iterable[tuple]:
    for path, kind, role, size_kb, stamp in entry.verify or ():
        yield path, kind, role, size_kb, _moment(stamp)


def _history(entry) -> Iterable[tuple]:
    """`entry.ledger` 는 명령이 붙인다 (`run_ledger.View`) - 스냅샷에는 없다."""

    for line in getattr(getattr(entry, "ledger", None), "lines", ()):
        checks = sorted({day for days in line.checks.values() for day in days})
        yield (line.path, line.start.isoformat(), line.known_start, None if line.gone else line.last.isoformat(),
               line.gone.isoformat() if line.gone else None, line.kb, line.peak, line.peak_at.isoformat(), len(checks),
               checks[-1].isoformat() if checks else None, " ".join(line.stages))


TABLES: Dict[str, Table] = {
    "accounts": Table("계정마다 잰 용량 · 증감 · 파일 수", (
        "measured_kb", "previous_kb", "change_kb", "files", "dirs", "completed_at", "failed_dirs"), _accounts),
    "runs": Table("run 폴더마다 크기와 지난 스캔 대비", (
        "path", "size_kb", "previous_kb", "change_kb", "state", "files", "cold_kb", "newest"), _runs),
    "history": Table("과제 이력 - 지운 run 까지", (
        "path", "start", "start_known", "last_seen", "deleted", "size_kb", "largest_kb", "largest_on", "check_days",
        "last_check", "stages"), _history),
    "growth": Table("용량이 변한 폴더", ("path", "size_kb", "previous_kb", "change_kb"), _growth),
    "files": Table("큰 파일", ("path", "size_kb", "previous_kb", "compared"), _files),
    "dirs": Table("바로 든 파일이 큰 폴더", ("path", "size_kb", "files", "previous_kb", "compared"), _dirs),
    "owners": Table("사람(파일 주인)마다", ("owner", "uid", "size_kb", "files", "previous_kb"), _owners),
    "verify": Table("검증 로그 · 결과 파일", ("path", "kind", "role", "size_kb", "modified"), _verify),
}


class UnknownAccount(Exception):
    """그런 이름의 계정이 없다."""


def rows_of(what: str, snapshot, accounts: Sequence[str] = ()) -> Tuple[List[str], List[list]]:
    """`(칸 이름들, 줄들)`. `accounts` 는 계정 이름 - 비우면 모두."""

    table = TABLES[what]
    entries = list(snapshot.accounts)
    if accounts:
        known = {entry.account_name for entry in entries}
        missing = [name for name in accounts if name not in known]
        if missing:
            raise UnknownAccount(", ".join(missing))
        entries = [entry for entry in entries if entry.account_name in set(accounts)]
    return ["account", *table.columns], [
        [entry.account_name, *row] for entry in entries
        # 한 바퀴도 못 끝낸 계정은 아직 낼 것이 없다
        if entry.last_completed_generation
        for row in table.rows(entry)]


def text_of(columns: Sequence[str], rows: Sequence[Sequence], form: str) -> str:
    if form == "json":
        return json.dumps([dict(zip(columns, row)) for row in rows], ensure_ascii=False, indent=1) + "\n"
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows([["" if value is None else _plain(value) for value in row] for row in rows])
    return out.getvalue()


def _plain(value):
    """참 · 거짓은 0/1 로. 글이 `=` `+` `-` `@` 로 시작하면 엑셀이 셈으로 읽으므로 앞에 `'` 를 붙인다."""

    if isinstance(value, bool):
        return int(value)
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value
