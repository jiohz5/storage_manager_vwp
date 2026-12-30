"""오류 리포트 - 코드 뒤에 있는 것을 사람 말로 (Qt 없음).

2026-12-23 사용자 "지금은 코드만 나오니까 무슨 내용을 내가 붙여 주는지도 몰라 · 오류 난 파일 위치를 리포트해
줘야 다음 버전에서 고치지 · 설명란도 별도로". 오류 보고 창(`gui.report_issue`)이 쓴다.

- 모으는 곳 둘: 이 창에서 난 것(`feedback.FeedbackLog.details`)과 **스캔에서 난 것**(밤 기록
  `scan_run_accounts.note`, 이레 치) - 스캔은 cron 프로세스라 창의 기록에는 없었다.
- 설명은 예외 종류와 글로 고른다 (`kind_of`) - 무슨 일 · 할 일 (`report_issue.why.<종류>.*`).
- 자리는 난 때 글로 남긴 것(`feedback.exception_place`)을 쓴다. 그것이 없는 옛 기록은 지금 소스로 코드를
  풀고 '어림' 이라 말한다 - 판이 다르면 줄이 다르다.
- `run_checks` 는 지금도 나는지 보는 점검 - 사용자 데이터는 건드리지 않는다.
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from . import __version__, feedback, i18n, lock_log, scan_lock, scan_store, sqlite_db, store

SCAN_DAYS = 7
SCAN_ROWS = 300
CHECK_TIMEOUT_SECONDS = 5.0

# 설명이 있는 종류 - `report_issue.why.<종류>.title|what|todo`.
BUSY, LONG_LOCK, SLOW, PERMISSION, DISK_FULL = "busy", "long_lock", "slow", "permission", "disk_full"
DISK_IO, CORRUPT, MISSING, TIMEOUT, MEMORY = "disk_io", "corrupt", "missing", "timeout", "memory"
LANE_DIED, WARNING, UNKNOWN = "lane_died", "warning", "unknown"
LOCK_STORY = "lock_story"      # 잠김의 까닭과 한 일 (`lock_item`)
GUARD_STORY = "guard_story"    # 밤 스캔이 건 세기로 돌지 못한 까닭 (`strength_item`)
STORIES = (LOCK_STORY, GUARD_STORY)
KINDS = (BUSY, LONG_LOCK, SLOW, PERMISSION, DISK_FULL, DISK_IO, CORRUPT, MISSING, TIMEOUT, MEMORY,
         LANE_DIED, WARNING, UNKNOWN) + STORIES

_WORDS = (
    (BUSY, ("database is locked", "database table is locked", "is busy")),
    (DISK_FULL, ("disk is full", "no space left", "disk quota exceeded")),
    (CORRUPT, ("malformed", "not a database", "disk image")),
    (PERMISSION, ("permission denied", "readonly database", "read-only", "operation not permitted")),
    (DISK_IO, ("disk i/o error", "input/output error", "stale file handle", "unable to open database")),
    (MISSING, ("no such file", "not a directory")),
    (TIMEOUT, ("timed out",)),
)
_TYPES = {"PermissionError": PERMISSION, "FileNotFoundError": MISSING, "NotADirectoryError": MISSING,
          "MemoryError": MEMORY, "TimeoutExpired": TIMEOUT, "TimeoutError": TIMEOUT}


@dataclass
class Item:
    code: str                                   # 숫자 없는 코드 `E-…-OE`
    level: str = "E"
    kind: str = UNKNOWN
    error: str = ""                             # `OperationalError: database is locked`
    message: str = ""                           # 그때 남긴 말
    places: List[Tuple[str, int, str]] = field(default_factory=list)   # 난 자리부터 (파일, 줄, 함수)
    exact: bool = True                          # 자리를 난 때 남겼나 (아니면 지금 소스로 푼 어림)
    version: str = ""                           # 난 판 (모르면 빈 글)
    scan: bool = False                          # 스캔(cron)에서 났나
    count: int = 1
    first: Optional[datetime] = None
    last: Optional[datetime] = None
    accounts: List[str] = field(default_factory=list)
    story: List[str] = field(default_factory=list)   # 설명을 통째로 (`lock_item`)

    def title(self) -> str:
        return i18n.t(f"report_issue.why.{self.kind}.title")

    def what(self) -> str:
        return i18n.t(f"report_issue.why.{self.kind}.what")

    def todo(self) -> str:
        return i18n.t(f"report_issue.why.{self.kind}.todo")

    def place_text(self) -> str:
        if not self.places:
            return "-"
        # DB 공통 통로(`sqlite_db`)는 어느 일이었는지 말하지 않는다 - 그것을 부른 자리를
        rel, line, _name = next((place for place in self.places if place[0] != "smvwp/sqlite_db.py"),
                                self.places[0])
        return f"{rel}:{line}"


def kind_of(error_type: str, text: str, level: str = "E", slow: bool = False) -> str:
    low = f"{text}".lower()
    if sqlite_db.LONG_WRITE_PREFIX in text or sqlite_db.LONG_READ_PREFIX in text:
        return LONG_LOCK
    for kind, words in _WORDS:
        if any(word in low for word in words):
            return kind
    if error_type in _TYPES:
        return _TYPES[error_type]
    if slow:
        return SLOW
    if "잠겨" in text or "잠김" in text:
        return BUSY
    return UNKNOWN if level == "E" else WARNING


def window_items(log: Optional[feedback.FeedbackLog]) -> List[Item]:
    """이 창에서 난 것 - 코드마다 하나."""

    if log is None:
        return []
    with log._mutex:
        details = {key: dict(value) for key, value in log.details.items()}
        tally = {key: list(value) for key, value in log.tally.items()}
    out = []
    for key, detail in details.items():
        count, first, last = tally.get(key, [1, time.time(), time.time()])
        error = ": ".join(part for part in (detail["kind"], detail["text"]) if part)
        # 예외 글이 먼저 - 남긴 말의 낱말이 까닭을 가리지 않게
        kind = kind_of(detail["kind"], detail["text"] or detail["message"], detail["level"], detail["slow"])
        out.append(Item(
            code=key, level=detail["level"], error=error, message=detail["message"], kind=kind,
            places=list(detail["places"]), version=__version__, count=count,
            first=datetime.fromtimestamp(first), last=datetime.fromtimestamp(last)))
    return out


_CODE = re.compile(r"^E(-[0-9A-Z]{5}){1,2}-[A-Z]{1,6}$")
_PLACE = re.compile(r"^\[V(\S+) ([^\]]+)\]\s*")
_ERROR = re.compile(r"(?:^|\s)([A-Za-z_.]*(?:Error|Exception|Expired|Interrupt|Exit)): ?(.*)$")


def parse_note(detail: str) -> dict:
    """밤 기록의 세부 (`nightly_scan._note`)를 조각으로 - 옛 형식(자리 없음)도."""

    code, _sep, rest = detail.partition(" ")
    if not _CODE.match(code):
        code, rest = "", detail
    version, places = "", []
    found = _PLACE.match(rest)
    if found:
        version, rest = found.group(1), rest[found.end():]
        for part in found.group(2).split(" < "):
            spot, _sep, name = part.partition(" ")
            rel, _sep, line = spot.rpartition(":")
            if line.isdigit():
                places.append((rel, int(line), name))
    error = _ERROR.search(rest)
    return {
        "code": code, "version": version, "places": places,
        "error_type": error.group(1) if error else "", "text": error.group(2) if error else rest,
        "where": rest[:error.start()].strip() if error else "",
    }


def scan_items(data_dir: Path, days: int = SCAN_DAYS, now: Optional[datetime] = None) -> List[Item]:
    """스캔에서 난 것 - 코드마다 하나로 묶어, 어느 계정들인지와 함께 (읽기만). 실행째 난 것(`scan_runs.end_note`,
    2026-12-24)은 계정 이름 대신 '실행 전체'."""

    journal, runs = scan_store.run_accounts, scan_store.runs
    if not scan_store.db_path(Path(data_dir)).exists():
        return []
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat()
    with scan_store.session(Path(data_dir)) as conn:
        rows = conn.execute(
            "SELECT a.account_name, a.note, COALESCE(a.ended_at, a.started_at, r.started_at) AS at "
            "FROM scan_run_accounts a JOIN scan_runs r ON r.run_id = a.run_id "
            "WHERE r.started_at >= ? AND a.note IS NOT NULL ORDER BY at DESC LIMIT ?",
            (since, SCAN_ROWS)).fetchall()
        rows += conn.execute(
            "SELECT '' AS account_name, end_note AS note, COALESCE(ended_at, started_at) AS at FROM scan_runs "
            "WHERE started_at >= ? AND (end_note LIKE ? OR end_note = ?) ORDER BY at DESC",
            (since, runs.END_ERROR + "|%", runs.END_KILLED)).fetchall()
    found: Dict[tuple, Item] = {}
    sources = None
    for row in rows:
        note, detail = journal.split_note(row["note"])
        if note not in (journal.NOTE_ERROR, journal.NOTE_CHECKPOINT, journal.NOTE_LANE_DIED, runs.END_KILLED):
            continue
        name = row["account_name"] or i18n.t("report_issue.whole_run")
        parts = parse_note(detail)
        at = _local(row["at"])
        key = (parts["code"] or note, parts["version"], parts["error_type"])
        item = found.get(key)
        if item is None:
            places, exact = parts["places"], bool(parts["places"])
            if not places and parts["code"]:
                if sources is None:
                    sources = _site_index()
                places = _guess(parts["code"], sources)
            error = ": ".join(part for part in (parts["error_type"], parts["text"]) if part)
            item = found[key] = Item(
                code=parts["code"] or "-", error=error, message=parts["where"], places=places, exact=exact,
                version=parts["version"], scan=True, count=0, first=at, last=at,
                kind=LANE_DIED if note in (journal.NOTE_LANE_DIED, runs.END_KILLED)
                else kind_of(parts["error_type"], parts["text"]))
        item.count += 1
        item.first = min((t for t in (item.first, at) if t is not None), default=None)
        if name not in item.accounts:
            item.accounts.append(name)
    return list(found.values())


def _site_index() -> dict:
    try:
        return feedback._site_index(feedback.working_tree_sources())
    except OSError:
        return {}


def _guess(code: str, index) -> List[Tuple[str, int, str]]:
    out = []
    for token in code.split("-")[1:-1]:
        for rel, line, _source in index.get(feedback.normalize(token), [])[:1]:
            out.append((rel, line, ""))
    return out


def _local(text) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment


def ordered(items: Sequence[Item]) -> List[Item]:
    """이야기(잠김 · 밤 세기)가 맨 앞, 그다음 오류 먼저, 그 안에서는 마지막에 난 것부터."""

    return sorted(items, key=lambda item: (STORIES.index(item.kind) if item.kind in STORIES else len(STORIES),
                                           item.level != "E", -item.last.timestamp() if item.last else 0.0))


# -- 잠김의 까닭과 한 일 ---------------------------------------------------------

# 붙잡은 코드 자리(`모듈.함수`)의 앞머리 -> 무슨 일이었나 (`report_issue.lock.job.*`). 앞의 것이 이긴다.
_JOBS = (("scan_store.results._delete_in_pieces", "prune"), ("scan_store.results.prune", "prune"),
         ("reports", "report"),
         ("scan_store.checkpoints.reset", "prune"), ("scan_store.snapshot_rows", "prune"),
         ("scan_store.results", "save"), ("scan_store.checkpoints", "save"), ("detail_scan", "save"),
         ("scan_store.changes", "finish"), ("scan_store.server", "load"), ("scan_store.runs", "journal"),
         ("scan_store.run_accounts", "journal"), ("health", "health"), ("scan_status", "screen"),
         ("dashboard", "screen"), ("store", "samples"), ("usage_log", "journal"))


def _job(where: str) -> str:
    name = next((job for head, job in _JOBS if where.startswith(head)), "other")
    return i18n.t(f"report_issue.lock.job.{name}")


def lock_item(data_dir: Path, days: int = SCAN_DAYS) -> Optional[Item]:
    """이레 동안의 DB 잠김을 한 건으로 - 누가 붙잡았나 · 그래서 무엇을 했나 · 아직 못 끝낸 계정.

    기다린 일이 없으면 None (오래 쥐었어도 아무도 안 막혔으면 말할 것이 없다)."""

    t = i18n.t
    events = lock_log.read(Path(data_dir), days)
    by: Dict[str, List[dict]] = {}
    for event in events:
        by.setdefault(event["kind"], []).append(event)
    acted = [event for event in events if event["kind"] != lock_log.HOLD]
    if not acted:
        return None
    holds, waits = by.get(lock_log.HOLD, []), by.get(lock_log.WAIT, [])
    guilty: Dict[tuple, dict] = {}
    unknown = 0
    # 쓰기를 시작조차 못 하면 기다림 없이 바로 미루거나 이어 재기로 간다 - 그것들도 '막힌 때' 다.
    blocked = [event for event in acted if event["kind"] in (lock_log.WAIT, lock_log.LATER, lock_log.SKIP)
               or event["kind"] == lock_log.AGAIN and not event.get("round")]
    for wait in blocked:
        found = lock_log.holders_of(wait, holds, sqlite_db.CONNECT_TIMEOUT_SECONDS)
        if not found:
            unknown += 1
            continue
        for hold in found:
            entry = guilty.setdefault((hold.get("role", "?"), hold.get("where", "?")),
                                      {"waits": 0, "longest": 0.0, "commit": 0.0, "hosts": set()})
            entry["waits"] += 1
            if float(hold.get("seconds") or 0) >= entry["longest"]:
                entry["longest"], entry["commit"] = float(hold.get("seconds") or 0), float(hold.get("commit") or 0)
            entry["hosts"].add(str(hold.get("host")))
    lines = [t("report_issue.lock.basics"), "", f"[{t('report_issue.lock.why')}]"]
    for (role, where), entry in sorted(guilty.items(), key=lambda pair: -pair[1]["waits"]):
        lines.append("- " + t("report_issue.lock.holder", job=_job(where), role=role, where=where,
                              host=", ".join(sorted(entry["hosts"])), waits=entry["waits"],
                              longest=f"{entry['longest']:.0f}"))
        if entry["commit"] > entry["longest"] / 2:      # 쥐고만 있었다 - 읽는 쪽이 안 끝나서
            lines.append("    " + t("report_issue.lock.holder_commit", commit=f"{entry['commit']:.0f}"))
    if unknown or not guilty:
        lines.append("- " + t("report_issue.lock.unknown", count=max(unknown, 1)))
    lines += ["", f"[{t('report_issue.lock.did')}]"]
    if waits:
        lines.append("- " + t("report_issue.lock.did_wait", count=len(waits),
                              minutes=f"{sum(float(w.get('seconds') or 0) for w in waits) / 60:.0f}"))
    if by.get(lock_log.LATER):
        lines.append("- " + t("report_issue.lock.did_later", count=len(by[lock_log.LATER])))
    skipped = by.get(lock_log.SKIP, [])
    if skipped:
        lines.append("- " + t("report_issue.lock.did_skip", count=len(skipped)))
        lines += [f"    {event.get('account')}: {event.get('path')}" for event in skipped[-MAX_SKIPPED:]]
    if by.get(lock_log.AGAIN):
        lines.append("- " + t("report_issue.lock.did_again", count=len(by[lock_log.AGAIN]),
                              names=_names(by[lock_log.AGAIN])))
    if by.get(lock_log.RECOVERED):
        lines.append("- " + t("report_issue.lock.recovered", names=_names(by[lock_log.RECOVERED])))
    left = _still_left(Path(data_dir), by.get(lock_log.LEFT, []))
    lines += ["", f"[{t('report_issue.lock.now')}]",
              t("report_issue.lock.left", names=", ".join(left)) if left else t("report_issue.lock.none_left")]
    last = acted[-1]["_at"].astimezone().replace(tzinfo=None)
    first = acted[0]["_at"].astimezone().replace(tzinfo=None)
    return Item(code="-", level="E" if left else "W", kind=LOCK_STORY, scan=True, count=len(waits) or len(acted),
                first=first, last=last, accounts=left, story=lines)


# 건 세기 그대로 돈 시간이 이만큼이면 말하지 않는다.
STRENGTH_FINE = 0.8


def strength_item(data_dir: Path, days: int = SCAN_DAYS) -> Optional[Item]:
    """지난 이레의 밤 · 주말이 건 세기로 돌지 못했으면 한 건으로 - 얼마나 · 어느 세기로 · 왜 낮췄나.

    2026-12-24 사용자 "마지막 완료일이 전부 다 오래되었음 · 평일 밤 7x16 인데 너무 안 돌아" - 오류가 아니라서 어디에도
    안 남던 것이다. 안전장치 기록(`loadguard`)에서 센다."""

    from . import loadguard, night_story

    t = i18n.t
    events = loadguard.read_events(Path(data_dir), days=days + 1.0)
    week = night_story.week_usage(Path(data_dir), events)
    if week is None or week.full_share >= STRENGTH_FINE:
        return None
    nights = [event for event in events if event.get("mode") in night_story.NIGHT_MODES]
    holds = [event for event in nights if event.get("kind") == loadguard.KIND_HOLD]

    def hours(seconds: float) -> str:
        return f"{seconds / 3600:.1f}"

    lines = [t("report_issue.guard.basics"), "", f"[{t('report_issue.guard.how_much', total=hours(week.total))}]",
             "- " + t("report_issue.guard.full", top=week.top or "?", hours=hours(week.full),
                      percent=int(round(100 * week.full_share)))]
    for name, spent in sorted(week.seconds.items(), key=lambda pair: -pair[1]):
        if name != week.top and spent >= 60:
            lines.append("- " + (t("report_issue.guard.held", hours=hours(spent)) if name == loadguard.HELD
                                 else t("report_issue.guard.level", level=name, hours=hours(spent))))
    lines += ["", f"[{t('report_issue.guard.why')}]"]
    for letter, meaning in loadguard.LETTERS:
        count = sum(1 for event in holds if letter in str(event.get("letters") or ""))
        if count:
            lines.append("- " + t("report_issue.guard.reason", count=count, reason=meaning))
    lines += ["  " + loadguard.event_text(event) for event in nights[-MAX_EVENTS:]]
    lines += ["", t("report_issue.guard.changed")]
    at = [event["_at"].astimezone().replace(tzinfo=None) for event in holds]
    return Item(code="-", level="W", kind=GUARD_STORY, scan=True, count=len(holds),
                first=min(at, default=None), last=max(at, default=None), story=lines)


def speed_lines(data_dir: Path) -> Tuple[str, List[str]]:
    """지난밤 계정마다 얼마나 빨리 읽었나 - `(한 줄 끝의 코드, 자세히 줄들)`. 느린 계정은 짐작되는 까닭까지 (`read_speed`).

    스캔 DB 를 열 수 없는 창이면 수집이 써 둔 파일에서 (`night_view`)."""

    from . import night_view, read_speed, run_history

    try:
        night = night_view.tell(Path(data_dir))[0]
    except Exception:
        night = night_view.read(Path(data_dir))[0]
    lines = []
    for block in sorted((block for block in (night.blocks if night is not None else ()) if block.started is not None),
                        key=lambda block: (block.started, block.position)):
        told = read_speed.line(block.speed)
        if not told:
            continue
        lines.append(f"{block.name} {run_history.span_text(block.started, block.ended)} · {told}")
        if block.speed.verdict in (read_speed.SLOW, read_speed.CRAWL, read_speed.USUAL):
            lines += ["    " + line for line in read_speed.tip(block.speed).split("\n")]
    return read_speed.code_token(night), lines


MAX_EVENTS = 12
MAX_SKIPPED = 10


def _names(events: Sequence[dict]) -> str:
    return ", ".join(dict.fromkeys(str(event.get("account")) for event in events))


def _still_left(data_dir: Path, events: Sequence[dict]) -> List[str]:
    """못 끝냈다고 적힌 뒤로 아직 바퀴를 끝내지 못한 계정 이름."""

    latest = {str(event.get("account_id")): event for event in events}
    if not latest or not scan_store.db_path(data_dir).exists():
        return [str(event.get("account")) for event in latest.values()]
    with scan_store.session(data_dir) as conn:
        states = scan_store.account_states(conn)
    out = []
    for account_id, event in latest.items():
        done = _aware(getattr(states.get(account_id), "last_completed_at", None))
        if done is None or done < event["_at"]:
            out.append(str(event.get("account")))
    return out


def _aware(text) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.astimezone()


# -- 점검 ---------------------------------------------------------------------

# 결과 -> (리포트의 글자, 창의 표시)
MARKS = {True: ("OK ", "✓"), False: ("NG ", "✗"), None: ("-- ", "–")}


@dataclass
class Check:
    name: str
    ok: Optional[bool]      # None - 지금은 알 수 없다 (스캔이 쓰고 있다)
    text: str
    kind: str = ""


def run_checks(data_dir: Path, timeout: float = CHECK_TIMEOUT_SECONDS) -> List[Check]:
    """지금도 나나 - DB 읽기 · 쓰기 잠금, 데이터 폴더 쓰기 · 여유. 잠금은 잡자마자 놓고 아무 줄도 안 바꾼다."""

    data_dir = Path(data_dir)
    out = []
    for key, path in (("scan", scan_store.db_path(data_dir)), ("samples", store.db_path(data_dir))):
        if not path.exists():
            out.append(Check(i18n.t(f"report_issue.check.{key}_read"), True, i18n.t("report_issue.check.no_db")))
            continue
        out.append(_check(f"{key}_read", lambda path=path: _read_db(path, timeout)))
        out.append(_check(f"{key}_write", lambda path=path: _lock_db(path, timeout)))
        # 스캔이 도는 동안 스캔 DB 가 잠깐 잠기는 것은 고장이 아니다 (2026-12-29 실기 'NG 스캔 DB 쓰기 잠금').
        if key == "scan" and scan_lock.is_locked(data_dir):
            for check in out[-2:]:
                if check.kind == BUSY:
                    check.ok, check.text = None, i18n.t("report_issue.check.scanning", seconds=f"{timeout:.0f}")
    out.append(_check("folder", lambda: _write_file(data_dir)))
    return out


def _check(key: str, work) -> Check:
    name = i18n.t(f"report_issue.check.{key}")
    started = time.monotonic()
    try:
        extra = work()
    except Exception as exc:
        kind = kind_of(type(exc).__name__, str(exc))
        return Check(name, False, i18n.t("report_issue.check.bad", title=i18n.t(f"report_issue.why.{kind}.title"),
                                         error=f"{type(exc).__name__}: {exc}"), kind)
    text = i18n.t("report_issue.check.ok", seconds=f"{time.monotonic() - started:.1f}")
    return Check(name, True, f"{text} · {extra}" if extra else text)


def _read_db(path: Path, timeout: float) -> str:
    conn = sqlite3.connect(str(path), timeout=timeout)
    try:
        conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        return f"{path.stat().st_size / 1024 / 1024:.0f}MB · {conn.execute('PRAGMA journal_mode').fetchone()[0]}"
    finally:
        conn.close()


def _lock_db(path: Path, timeout: float) -> str:
    conn = sqlite3.connect(str(path), timeout=timeout, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
        return ""
    finally:
        conn.close()


def _write_file(data_dir: Path) -> str:
    path = data_dir / f".error-check-{os.getpid()}"
    try:
        path.write_text("ok", encoding="utf-8")
    finally:
        if path.exists():
            path.unlink()
    return ""


# -- 글로 ---------------------------------------------------------------------

def item_lines(item: Item) -> List[str]:
    """한 건의 설명 - 창의 설명 칸과 리포트가 같은 글."""

    t = i18n.t
    if item.story:
        return list(item.story)
    out = [f"{t('report_issue.field.what')}: {item.what()}", f"{t('report_issue.field.todo')}: {item.todo()}"]
    if item.places:
        label = t("report_issue.field.place" if item.exact else "report_issue.field.place_guess")
        out.append(f"{label}:")
        out += [f"  {rel}:{line}" + (f"  {name}()" if name else "") for rel, line, name in item.places]
    if item.error:
        out.append(f"{t('report_issue.field.error')}: {item.error}")
    if item.message:
        out.append(f"{t('report_issue.field.message')}: {item.message}")
    if item.accounts:
        out.append(f"{t('report_issue.field.accounts')}: {', '.join(item.accounts)}")
    stamp = " ~ ".join(dict.fromkeys(moment.strftime("%m-%d %H:%M") for moment in (item.first, item.last)
                                     if moment is not None))
    out.append(f"{t('report_issue.field.when')}: {stamp or '-'} · {t('report_issue.times', count=item.count)}")
    out.append(f"{t('report_issue.field.code')}: {item.code}" + (f" (V{item.version})" if item.version else ""))
    return out


def report_text(items: Sequence[Item], checks: Sequence[Check] = (), line: str = "") -> str:
    """넘길 리포트 전체 - 코드를 풀지 않아도 읽힌다."""

    t = i18n.t
    out = [t("report_issue.report_head", version=__version__,
             at=datetime.now().strftime("%Y-%m-%d %H:%M"), count=len(items))]
    if line:
        out.append(line)
    for number, item in enumerate(items, 1):
        source = t("report_issue.from_scan" if item.scan else "report_issue.from_window")
        out += ["", f"[{number}] {item.title()} · {source}"] + item_lines(item)
    if checks:
        out += ["", f"== {t('report_issue.check.title')}"]
        out += [f"{MARKS[check.ok][0]} {check.name}: {check.text}" for check in checks]
    return "\n".join(out)
