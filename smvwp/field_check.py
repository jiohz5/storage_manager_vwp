"""`smvwp_cli.py diagnose` - 실기 확인 항목을 한 번에 읽어 보고서 파일 하나로 (Qt 화면 없음).

## 왜

실기(폐쇄망 RHEL)에서 확인할 것이 여러 군데에 흩어져 있었다 - `status`, `load`,
로그 몇 개, `crontab -l`, `df`, 파이썬 모듈. 하나씩 부탁하고 하나씩 옮겨 받으면
몇 번을 오가야 한다. 이 명령 한 번이면 개발 쪽이 다음 결정을 내리는 데 필요한
숫자가 파일 하나에 모이고, 그 파일을 그대로 붙여 주면 된다.

## 지키는 것

- **읽기만 한다.** 데이터를 지우거나 바꾸지 않는다 (보고서는 지금 폴더나 집 폴더에).
  이 모듈이 직접 여는 DB 는 읽기 전용(`mode=ro`)이고, 없는 DB 는 만들지 않는다.
  `status` 와 같은 읽기(상태·스캔 순서·데이터 폴더)는 평소 길로 열므로, 업데이트 직후
  처음이면 DB 가 새 판의 인덱스를 거기서 만든다 - `status` 를 돌린 것과 같다.
- 항목 하나가 실패해도(NFS 가 답하지 않아도) 나머지는 낸다 - 실패한 자리에 까닭을 적는다.
  바깥 명령에는 모두 제한 시간이 있다.
- 계정 **경로**·파일 이름·다른 사람의 프로세스 명령줄은 넣지 않는다. 계정 이름과
  호스트 이름은 들어간다 (밤 순서와 수집 장비를 보려면 필요하다).
- 돌리는 동안 절마다 터미널에 한 줄씩 (몇 번째·무엇·걸린 시간), 오래 걸리는 절은
  10초마다 "아직 읽는 중" 을 낸다 - 멈춘 것인지 느린 것인지, 어디서 느린지 보이게.
  보고서 요약에도 총 시간과 가장 오래 걸린 절이 들어간다.
- 맨 위 '요약' 은 짧은 줄 몇 개다. 폐쇄망이라 복사가 안 되면 그것만 옮겨 적어도
  대부분의 결정을 내릴 수 있게 한다.
- 파일을 못 꺼내고 요약 문장을 옮겨 적기도 버거우면 **진단 코드** 두 줄 (2026-12-06):
  요약의 수를 터미널의 `[SM …]` 경고 코드처럼 몇 글자로 (`CODE_FIELDS`). 쓰기 잠금 ·
  화면 멈춤의 자리는 다섯 글자 지문(`feedback.site_code`)이라 개발 쪽이 `smvwp_cli.py fb`
  로 그 판의 소스 줄까지 되짚는다 (`decode_code`).
"""

from __future__ import annotations

import functools
import glob
import os
import platform
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import __version__, feedback

# 로그에서 볼 꼬리 (파일마다). cron 로그는 덧붙이기만 해서 클 수 있다.
LOG_TAIL_BYTES = 2 * 1024 * 1024
# 부하 안전장치 기록을 며칠 치 보나 (`_load_guard`).
GUARD_DAYS = 7
# 바깥 명령의 제한 시간 - NFS 가 답하지 않으면 df 가 멈춘다.
COMMAND_TIMEOUT = 15
# 보고서에 싣는 최근 야간 실행 수와 밤 순서 줄 수.
RUNS_SHOWN = 7
QUEUE_SHOWN = 15

HOW_TO_RETURN = """\
돌려주는 법
  1. 이 파일을 통째로 복사해 Claude 대화창에 붙여 넣어 주세요.
     너무 길어 안 들어가면 '요약' 절과 '!' 로 시작하는 줄만.
  2. 복사가 안 되면(폐쇄망) '진단 코드' 두 줄(SM D…)만 옮겨 쳐 주세요 - 요약의 수가
     다 들어 있습니다. 둘 다 어려우면 첫 줄만.
  3. 붙이기 전에 한 번 훑어 주세요. 계정 이름·호스트 이름은 들어 있고,
     계정 경로·파일 이름·남의 프로세스 명령줄은 넣지 않았습니다.
  이 명령은 읽기만 했습니다 - 데이터를 지우거나 바꾸지 않았습니다."""

_REASONS = {"resume": "하다 만", "never": "한 번도 못 끝냄", "overdue": "오래 못 봄",
            "changed": "많이 변함", "age": "차례"}
_KEEP = {"days": "{}일", "generations": "세대 {}개", "forever": "지우지 않음",
         "capped": "최대 {}", "current": "지금 것만", "per_item": "항목마다"}
_STATES = {"done": "끝", "doing": "하는 중", "waiting": "대기", "unseen": "못 봄"}


TICK_SECONDS = 10.0


class Report:
    """절(section)마다 줄을 모은다. 요약 줄은 따로 모아 맨 위에 둔다."""

    def __init__(self, progress: Optional[Callable[[str], None]] = None, total: int = 0,
                 tick_seconds: float = TICK_SECONDS) -> None:
        self.summary: List[str] = []
        self.sections: List[Tuple[str, List[str]]] = []
        self.spent: List[Tuple[str, float]] = []
        self.codes: Dict[str, list] = {}            # 진단 코드의 칸 (`CODE_FIELDS`)
        self.flags: Dict[str, Optional[bool]] = {}  # 되나 / 안 되나 (`FLAGS`)
        self.progress = progress
        self.total = total
        self.tick_seconds = tick_seconds
        self.started = time.monotonic()

    def _say(self, line: str) -> None:
        if self.progress is not None:
            try:
                self.progress(line)
            except Exception:   # 터미널이 닫혀도 보고서는 끝까지 만든다
                pass

    def section(self, title: str, fill: Callable[[List[str]], None]) -> None:
        lines: List[str] = []
        number = len(self.sections) + 1
        tag = f"[{number:>2}/{self.total}]" if self.total else f"[{number:>2}]"
        self._say(f"{tag} {title} ...")
        started = time.monotonic()
        done = threading.Event()

        def tick() -> None:   # 오래 걸리는 절: 멈춘 것이 아님을 보인다
            while not done.wait(self.tick_seconds):
                self._say(f"      ... 아직 읽는 중 ({time.monotonic() - started:.0f}초)")

        ticker = threading.Thread(target=tick, daemon=True)
        if self.progress is not None:
            ticker.start()
        try:
            fill(lines)
        except Exception as exc:   # 한 절이 실패해도 나머지는 낸다
            lines.append(f"! 읽지 못함: {type(exc).__name__}: {exc}")
        finally:
            done.set()
        spent = time.monotonic() - started
        if spent >= 1.0:
            lines.append(f"(이 절을 읽는 데 {spent:.1f}초)")
        self.sections.append((title, lines))
        self.spent.append((title, spent))
        failed = any(line.startswith("! 읽지 못함") for line in lines)
        self._say(f"{tag} {title} - {spent:.1f}초{' (실패)' if failed else ''}"
                  f" (지금까지 {time.monotonic() - self.started:.0f}초)")

    def timing_note(self) -> None:
        """요약에 총 시간과 오래 걸린 절 - 점검 자체가 느리면 어디인지 보이게."""

        total = time.monotonic() - self.started
        slow = sorted(self.spent, key=lambda item: item[1], reverse=True)[:3]
        slow = [f"{title.split(' (')[0]} {spent:.0f}초" for title, spent in slow if spent >= 1.0]
        self.note(f"점검 걸린 시간: {total:.0f}초" + (f" (오래: {', '.join(slow)})" if slow else ""))
        self.code("T", total)

    def note(self, line: str) -> None:
        self.summary.append(line)

    def code(self, letter: str, *values) -> None:
        """진단 코드의 한 칸 - 값은 수 · 글자 · None(모름 -> x)."""

        self.codes[letter] = list(values)

    def flag(self, name: str, value: Optional[bool]) -> None:
        self.flags[name] = value

    def code_lines(self) -> List[str]:
        """`SM D1206.6 S0 C3.2-15-1 ...` 두 줄 - 앞 줄이 먼저 볼 것 (`CODE_LINES`)."""

        failed = [index for index, (_title, lines) in enumerate(self.sections, start=1)
                  if any(line.startswith("! 읽지 못함") for line in lines)]
        codes = dict(self.codes)
        codes["R"] = failed or [0]
        codes["F"] = ["".join(_flag_char(self.flags.get(name)) for name, _label in FLAGS)]
        head = f"SM D{feedback.version_code()}"
        out = []
        for letters in CODE_LINES:
            parts = [letter + "-".join(_code_value(value) for value in codes[letter])
                     for letter in letters if letter in codes]
            out.append(" ".join([head] + parts))
        return out

    def render(self, header: str) -> str:
        out = [header, "", HOW_TO_RETURN, "", "== 요약 =="]
        out += [f"  {line}" for line in self.summary] or ["  (없음)"]
        out += ["", f"== {CODE_TITLE} =="]
        out += [f"  {line}" for line in self.code_lines()]
        for index, (title, lines) in enumerate(self.sections, start=1):
            out += ["", f"== {index}. {title} =="]
            out += [f"  {line}" for line in lines] or ["  (없음)"]
        out += ["", "-- 끝 --", ""]
        return "\n".join(out)


# -- 도구 --------------------------------------------------------------------

def _utc(stamp) -> Optional[datetime]:
    try:
        value = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _ago(stamp, now: datetime) -> str:
    then = _utc(stamp)
    if then is None:
        return "?"
    minutes = int((now - then).total_seconds() // 60)
    if minutes < 0:
        return "앞날(시계?)"
    if minutes < 90:
        return f"{minutes}분 전"
    if minutes < 48 * 60:
        return f"{minutes // 60}시간 전"
    return f"{minutes // (24 * 60)}일 전"


def _local(stamp) -> str:
    then = _utc(stamp)
    return then.astimezone().strftime("%m-%d %H:%M") if then else "?"


def _mb(size: Optional[int]) -> str:
    if size is None:
        return "?"
    return f"{size / 1024 / 1024:.1f}MB"


def _run(argv: List[str]) -> Tuple[int, str]:
    """`(종료 코드, 출력)` - 실패해도 예외를 내지 않는다."""

    try:
        done = subprocess.run(argv, capture_output=True, timeout=COMMAND_TIMEOUT, check=False)
    except FileNotFoundError:
        return 127, "명령 없음"
    except subprocess.TimeoutExpired:
        return 124, f"{COMMAND_TIMEOUT}초 안에 끝나지 않음"
    text = (done.stdout or b"") + (done.stderr or b"")
    return done.returncode, text.decode("utf-8", errors="replace").strip()


@contextmanager
def read_only(path: Path):
    """DB 를 읽기 전용으로 열고 닫는다. 없으면 FileNotFoundError - 새로 만들지 않는다."""

    if not path.exists():
        raise FileNotFoundError(f"{path.name} 없음")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _columns(conn, table: str) -> set:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _tail_lines(path: Path) -> List[str]:
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - LOG_TAIL_BYTES))
            raw = stream.read()
    except OSError:
        return []
    lines = raw.decode("utf-8", errors="replace").splitlines()
    return lines[1:] if size > LOG_TAIL_BYTES else lines


def _mount_of(path: Path) -> Optional[Tuple[str, str, str]]:
    """`(장치, 종류, 옵션)` - /proc/mounts 에서 가장 긴 접두어. 리눅스가 아니면 None."""

    try:
        mounts = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    target = os.path.realpath(str(path))
    best = None
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        point = parts[1].replace("\\040", " ")
        if target == point or target.startswith(point.rstrip("/") + "/"):
            if best is None or len(point) > len(best[0]):
                best = (point, parts[0], parts[2], parts[3])
    return best[1:] if best else None


# -- 절마다 -------------------------------------------------------------------

def _machine(report: Report, data_dir: Path, lines: List[str]) -> None:
    host = socket.gethostname()
    release = ""
    for name in ("/etc/redhat-release", "/etc/os-release"):
        try:
            release = Path(name).read_text(encoding="utf-8").splitlines()[0]
            break
        except (OSError, IndexError):
            continue
    libc = " ".join(platform.libc_ver()) or "?"
    lines.append(f"호스트 {host}  /  {release or platform.platform()}  /  glibc {libc}")
    lines.append(f"python {platform.python_version()}  ({sys.executable})")
    lines.append(f"판 {__version__}  /  CPU {os.cpu_count()}개")
    mount = _mount_of(data_dir)
    if mount:
        device, kind, options = mount
        version = next((part for part in options.split(",") if part.startswith("vers=")), "")
        lines.append(f"데이터 폴더의 파일시스템: {kind} {version}".rstrip())
    old = os.umask(0o022)
    os.umask(old)
    lines.append(f"이 셸의 umask {old:03o}")
    report.note(f"판 {__version__} | 호스트 {host.split('.')[0]} | python "
                f"{platform.python_version()} | 데이터 {mount[1] if mount else '?'}")


def _status(report: Report, data_dir: Path, config, lines: List[str]) -> None:
    from . import scan_store, status_check, store

    missing = [path.name for path in (store.db_path(data_dir), scan_store.db_path(data_dir))
               if not path.exists()]
    if missing:
        lines.append(f"! DB 가 없어 건너뜀: {', '.join(missing)}")
        report.note("상태: DB 없음 - 수집이 한 번도 안 돈 데이터 폴더")
        report.code("S", 9)
        return
    items = status_check.gather(data_dir, config)
    lines.extend(status_check.render(items).splitlines())
    worst = status_check.worst(items)
    flagged = [item.label for item in items if item.level in (status_check.WARN, status_check.BAD)]
    report.note(f"상태 {worst}" + (f" ({', '.join(flagged)})" if flagged else ""))
    letters = "".join(STATUS_LETTERS.get(item.key, ("?", ""))[0] for item in items
                      if item.level in (status_check.WARN, status_check.BAD))
    level = {status_check.OK: 0, status_check.WARN: 1, status_check.BAD: 2}.get(worst, 1)
    report.code("S", level, *([letters] if letters else []))
    for item in items:
        if item.key == "summaries" and item.level != status_check.OK:
            report.note("! prepare 필요: " + item.value)


def _cycle(report: Report, data_dir: Path, config, lines: List[str]) -> None:
    from . import cycle

    timing = cycle.read_timing(data_dir)
    if timing is None:
        lines.append("기록 없음 (view/cycle.json) - 이 판으로 수집이 아직 한 번도 안 돌았다")
        report.note("수집 시간: 기록 없음")
        report.code("C", None)
        return
    interval = max(60, int(config.settings.collector_interval_seconds))
    lines.append(f"마지막 한 바퀴: {_local(timing['finished_at'])} 끝, 장비 {timing['host']}, "
                 f"합계 {timing['total']:.1f}초 (간격 {interval // 60}분)")
    parts = sorted(timing["seconds"].items(), key=lambda pair: -pair[1])
    for name, seconds in parts:
        lines.append(f"  {name:<9} {seconds:7.2f}초")
    shown = " ".join(f"{name} {seconds:.1f}" for name, seconds in parts if seconds >= 0.05)
    report.note(f"수집 {timing['total']:.1f}초 / 간격 {interval // 60}분 ({shown or '모두 0.1 미만'})")
    outcome = timing.get("server_sample") or "기록 없음 (이 판 이전 수집)"
    mark = "" if outcome.startswith("저장 (") else "! "
    lines.append(f"{mark}이 바퀴의 서버 부하 표본: {outcome}")
    report.note(f"{mark}마지막 수집의 서버 부하 표본: {outcome[:120]}")
    report.code("C", float(timing["total"]), interval // 60, outcome.startswith("저장 ("))


def _df(report: Report, config, lines: List[str]) -> None:
    from . import collector
    from .config import enabled_accounts

    code, text = _run(["df", "--version"])
    lines.append(f"df: {text.splitlines()[0] if text else '?'}")
    accounts = enabled_accounts(config)
    if not accounts:
        lines.append("켜진 계정이 없어 건너뜀")
        return
    account = accounts[0]
    started = time.monotonic()
    code, text = _run(["df", "-k", f"--output={collector.DF_OUTPUT_COLUMNS}", "--", account.path])
    one = time.monotonic() - started
    parsed = collector._parse_combined(text) if code == 0 else None
    if parsed is not None:
        lines.append(f"한 번 묻기(--output): 됨  ({one:.2f}초, 계정 '{account.name}')")
        bytes_part, inode_part = parsed
        lines.append(f"  용량 {bytes_part.pct:.0f}%  inode "
                     f"{'모름(-)' if inode_part.pct is None else f'{inode_part.pct:.0f}%'}")
        report.note("df 한 번 묻기: 됨")
        report.flag("df", True)
    else:
        reason = text.splitlines()[-1] if text else f"exit={code}"
        lines.append(f"! 한 번 묻기(--output): 안 됨 - {reason[:200]}")
        lines.append("  (그래도 수집은 예전 두 번 묻기로 돈다)")
        report.note("! df 한 번 묻기: 안 됨")
        report.flag("df", False)
    started = time.monotonic()
    code_k, _ = _run(["df", "-Pk", "--", account.path])
    code_i, _ = _run(["df", "-Pi", "--", account.path])
    lines.append(f"예전 두 번 묻기: {time.monotonic() - started:.2f}초 (exit {code_k}, {code_i})")


def _home(report: Report, data_dir: Path, config, lines: List[str]) -> None:
    from . import home_view

    path = home_view.view_path(data_dir)
    try:
        info = path.stat()
    except FileNotFoundError:
        lines.append("! view/home.json 없음 - 창은 DB 에서 읽는다")
        report.note("! 홈 결과 파일 없음")
        report.flag("home", False)
        report.code("H", None)
        return
    readable = bool(info.st_mode & 0o004) if os.name == "posix" else True
    problem = home_view.problem(data_dir, config)
    lines.append(f"view/home.json {_mb(info.st_size)}, 고친 때 "
                 f"{_ago(datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(), datetime.now(timezone.utc))}, "
                 f"권한 {oct(info.st_mode & 0o777)}, 남이 읽기 {'됨' if readable else '안 됨'}")
    lines.append(f"창이 쓸 수 있나: {'예' if problem is None else '아니오 - ' + problem}")
    from_file = from_db = 0
    slow = []
    for log in sorted((data_dir / "logs").glob("gui-*.log*")):
        for line in _tail_lines(log):
            if "홈을 결과 파일에서 읽었습니다" in line:
                from_file += 1
            elif "홈 데이터를 읽는 데" in line:
                from_db += 1
                slow.append(line)
    lines.append(f"창 기록(gui-*.log): 결과 파일에서 {from_file}번, 5초 넘게 DB 에서 {from_db}번")
    for line in slow[-3:]:
        lines.append(f"  {line[:240]}")
    report.note(f"홈 파일 {'정상' if problem is None else problem}, 남이 읽기 "
                f"{'됨' if readable else '안 됨'}, 창이 파일에서 {from_file}번 / 느린 DB {from_db}번")
    report.flag("home", problem is None)
    report.flag("home_read", readable)
    report.code("H", from_file, from_db)

    from . import scan_view

    scan_path = scan_view.view_path(data_dir)
    scan_problem = scan_view.problem(data_dir, config)
    try:
        scan_info = scan_path.stat()
        lines.append(f"view/scan.json {_mb(scan_info.st_size)}, 고친 때 "
                     f"{_ago(datetime.fromtimestamp(scan_info.st_mtime, timezone.utc).isoformat(), datetime.now(timezone.utc))}"
                     f", 창이 쓸 수 있나: {'예' if scan_problem is None else '아니오 - ' + scan_problem}")
    except FileNotFoundError:
        lines.append("! view/scan.json 없음 - 창은 상세 스캔 상태를 스캔 DB 에서 읽는다")
    report.flag("scan_view", scan_problem is None)
    report.note(f"{'' if scan_problem is None else '! '}상세 스캔 파일 "
                f"{'정상' if scan_problem is None else scan_problem}")


def _night(report: Report, data_dir: Path, config, lines: List[str]) -> None:
    from . import scan_store

    with read_only(scan_store.db_path(data_dir)) as conn:
        columns = _columns(conn, "scan_runs")
        total, first = conn.execute("SELECT COUNT(*), MIN(started_at) FROM scan_runs").fetchone()
        lines.append(f"실행 기록 {total}줄, 처음 {_local(first) if first else '-'}")
        wanted = [name for name in ("cpu_system_percent_avg", "cpu_system_percent_peak",
                                    "load_avg_1m", "memory_peak_percent", "rss_peak_kb",
                                    "parallel_accounts") if name in columns]
        rows = conn.execute(
            "SELECT run_id, triggered_by, started_at, ended_at, status"
            + "".join(f", {name}" for name in wanted)
            + " FROM scan_runs ORDER BY started_at DESC LIMIT ?", (RUNS_SHOWN,)).fetchall()
        lines.append("최근 실행 (시작 / 걸린 시간 / 결과 / 누가 / 잰 디렉터리 / 시간당 / CPU평균·최고 / load / 메모리최고 / RSS최고)")
        for row in rows:
            start, end = _utc(row["started_at"]), _utc(row["ended_at"])
            hours = (end - start).total_seconds() / 3600 if start and end else None
            dirs = scan_store.checkpoints_done_between(
                conn, row["started_at"], row["ended_at"] or datetime.now(timezone.utc).isoformat())
            rate = f"{dirs / hours:.0f}" if hours else "-"

            def value(name, fmt):
                return fmt.format(row[name]) if name in wanted and row[name] is not None else "-"

            if row is rows[0]:
                state = "r" if row["ended_at"] is None else RUN_LETTERS.get(row["status"], "?")
                report.code("N", state, hours, dirs / hours if hours else None,
                            row["cpu_system_percent_avg"] if "cpu_system_percent_avg" in wanted else None,
                            row["cpu_system_percent_peak"] if "cpu_system_percent_peak" in wanted else None)
            lines.append(
                f"  {_local(row['started_at'])} / {f'{hours:.1f}h' if hours is not None else '도는 중'}"
                f" / {row['status']} / {row['triggered_by']} / {dirs} / {rate}"
                f" / {value('cpu_system_percent_avg', '{:.0f}')}·{value('cpu_system_percent_peak', '{:.0f}')}%"
                f" / {value('load_avg_1m', '{:.1f}')} / {value('memory_peak_percent', '{:.0f}')}%"
                f" / {value('rss_peak_kb', '{:.0f}')}KB")
        if rows:
            last = rows[0]
            report.note(f"야간 마지막 {_local(last['started_at'])} {last['status']}, 기록 {total}줄")
        else:
            report.code("N", None)
    _night_order(report, data_dir, config, lines)


def _night_order(report: Report, data_dir: Path, config, lines: List[str]) -> None:
    from . import nightly_scan, scan_overview, store

    snapshot = nightly_scan.get_status_snapshot(data_dir, config)
    with read_only(store.db_path(data_dir)) as conn:
        samples = store.latest_samples(conn, [account.account_id for account in config.accounts])
    overview = scan_overview.build(snapshot, config, samples)
    pass_lines(report, overview, config, lines)
    # 하루 한 바퀴 되나 (`daily_pass` - 2026-12-16 "꼭 하루 한 바퀴 돌릴 수 있는지").
    from . import daily_pass

    daily = daily_pass.build(overview, config)
    if daily.verdict != daily_pass.VERDICT_NONE:
        lines.append(daily_pass.code_text(daily))
        for _key, text, _tip in daily.levers:
            lines.append(f"  올릴 것: {text}")
    queue = overview.queue
    lines.append(f"다음에 도는 순서 (앞 {min(QUEUE_SHOWN, len(queue))}개 / {len(queue)}개)")
    for item in queue[:QUEUE_SHOWN]:
        lines.append(f"  {item.order:>3}. {item.name}  {_STATES.get(item.state, item.state)}"
                     f"  까닭={_REASONS.get(item.reason, item.reason)}"
                     f"  디렉터리 {item.done_dirs}/{item.total_dirs}{'(어림)' if item.estimated_total else ''}")


def pass_lines(report: Report, overview, config, lines: List[str]) -> None:
    """이번 바퀴를 어디까지 돌았나 - 글 한 줄과 코드 `B<끝>-<남음>-<못 봄>-<남은 것 중 백업>`. 다 돌았으면 다음 바퀴는 언제."""

    from . import health, scan_overview

    when = scan_overview.next_start_text(overview)
    lines.append(f"이번 바퀴: 끝 {overview.count(scan_overview.DONE)} · 하는 중 "
                 f"{overview.count(scan_overview.DOING)} · 대기 {overview.count(scan_overview.WAITING)}"
                 f" · 못 봄 {overview.count(scan_overview.UNSEEN)}  (시간으로 {scan_overview.percent_text(overview)})"
                 + (f" · 다음 바퀴 {when}" if when else ""))
    # 남은 것 중 백업 - 밤은 프로젝트 몫부터 돌므로(판 .13.1) 아침에 남은 것이 백업뿐인지 본다.
    by_id = {account.account_id: account for account in config.accounts}
    backups_left = sum(1 for item in overview.remaining
                       if item.account_id in by_id and health.looks_like_backup(by_id[item.account_id]))
    report.code("B", overview.count(scan_overview.DONE), len(overview.remaining),
                overview.count(scan_overview.UNSEEN), backups_left)
    report.note(f"스캔 바퀴: 끝 {overview.count(scan_overview.DONE)} / 남음 {len(overview.remaining)}"
                f" (그중 백업 {backups_left}) / 못 봄 {overview.count(scan_overview.UNSEEN)}")


def _search(report: Report, data_dir: Path, config, lines: List[str]) -> None:
    """이름 목록 - 크기 순회가 남긴다 (2026-12-06). 계정마다 언제 것이고 얼마나 큰가.

    경로는 적지 않는다 (보고서는 밖으로 나간다). 로그의 '이름 목록' 줄은 바퀴 끝에 잇는 데
    든 시간 - 밤을 얼마나 늘렸나."""

    from . import search_index

    on = [account for account in config.accounts if account.search_indexing]
    total = search_index.total_bytes(data_dir)
    legacy = search_index.legacy_db_path(data_dir)
    lines.append(f"이름 목록을 켠 계정: {len(on)}개 / {len(config.accounts)}개 · names/ {_mb(total)}"
                 + (f" · 예전 search_index.db {_mb(legacy.stat().st_size)} (안 씀)"
                    if legacy.exists() else ""))
    ready = 0
    for account in on:
        head = search_index.manifest(data_dir, account.account_id)
        busy = search_index.collecting(data_dir, account.account_id)
        if head is None:
            lines.append(f"  {account.name}: 아직 없음" + (" (모으는 중)" if busy else ""))
            continue
        ready += 1
        lines.append(f"  {account.name}: {int(head.get('lines') or 0):,}개, "
                     f"{_mb(head.get('bytes'))}, 바퀴 {head.get('generation')} 끝 "
                     f"{_local(head.get('finished_at'))}"
                     + (" · 일부 (바퀴 도중에 켬)" if head.get("partial") else "")
                     + (" · 다음 바퀴 모으는 중" if busy else ""))
    spent = []
    for log in sorted((data_dir / "logs").glob("*.log*")):
        spent += [line for line in _tail_lines(log) if "이름 목록 " in line and "초" in line]
    seconds = []
    for line in spent:
        try:
            seconds.append(float(line.rsplit(",", 1)[1].strip().split("초")[0]))
        except (IndexError, ValueError):
            pass
    lines.append(f"로그의 '이름 목록' 줄 (바퀴 끝에 잇기): {len(spent)}개, 합계 {sum(seconds):.0f}초")
    for line in spent[-8:]:
        lines.append(f"  {line[:200]}")
    report.note(f"이름 목록: 켠 계정 {len(on)}개 · 목록 있음 {ready}개 · {_mb(total)}")
    report.code("G", len(on), ready, (total or 0) / 1024 / 1024, float(sum(seconds)))


def _server_load(report: Report, data_dir: Path, lines: List[str]) -> None:
    from . import scan_store

    since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    with read_only(scan_store.db_path(data_dir)) as conn:
        rows = conn.execute(
            "SELECT source, COUNT(*), MIN(sampled_at), MAX(sampled_at) FROM server_samples "
            "WHERE sampled_at >= ? GROUP BY source", (since,)).fetchall()
        newest = conn.execute("SELECT MAX(sampled_at) FROM server_samples").fetchone()[0]
    counts = {row[0]: row[1] for row in rows}
    for row in rows:
        lines.append(f"최근 7일 {row[0]}: {row[1]}개 ({_local(row[2])} ~ {_local(row[3])})")
    if not rows:
        lines.append("! 최근 7일 표본 없음")
    lines.append(f"가장 최근 표본: {_ago(newest, datetime.now(timezone.utc)) if newest else '한 번도 없음'}")
    mentions = []
    for log in sorted((data_dir / "logs").glob("*.log*")):
        mentions += [line for line in _tail_lines(log) if "서버 부하 표본" in line]
    lines.append(f"로그의 '서버 부하 표본' 줄: {len(mentions)}개")
    for line in mentions[-5:]:
        lines.append(f"  {line[:240]}")
    expected = 7 * 96
    last = _utc(newest) if newest else None
    report.code("L", counts.get("collector", 0), counts.get("scan", 0),
                (datetime.now(timezone.utc) - last).total_seconds() / 3600 if last else None)
    report.note(f"부하 표본 7일: 수집기 {counts.get('collector', 0)}개 (기대 약 {expected})"
                f" · 스캔 {counts.get('scan', 0)}개 · 마지막 "
                f"{_ago(newest, datetime.now(timezone.utc)) if newest else '없음'}")


USAGE_DAYS = 30


def _usage(report: Report, data_dir: Path, lines: List[str]) -> None:
    """무엇이 실제로 쓰이나 - 다음에 무엇을 앞으로 빼고 무엇을 접을지의 근거.

    보기 전용 창(데이터 폴더에 쓸 수 없는 사람)은 기록을 남기지 못한다 - 그 사람들은
    여기 없다."""

    from . import scan_store, usage_log

    since = (datetime.now(timezone.utc) - timedelta(days=USAGE_DAYS)).isoformat()
    with read_only(scan_store.db_path(data_dir)) as conn:
        people = conn.execute(
            "SELECT user_name, COUNT(*) AS events, COUNT(DISTINCT substr(happened_at, 1, 10)) AS days "
            "FROM usage_events WHERE happened_at >= ? GROUP BY user_name ORDER BY events DESC",
            (since,)).fetchall()
        actions = conn.execute(
            "SELECT action, COUNT(*) AS events, COUNT(DISTINCT user_name) AS users, "
            "MAX(happened_at) AS last FROM usage_events WHERE happened_at >= ? "
            "GROUP BY action ORDER BY events DESC", (since,)).fetchall()
    if not people:
        lines.append(f"! 최근 {USAGE_DAYS}일 사용 기록 없음")
        report.note(f"사용 {USAGE_DAYS}일: 기록 없음")
        report.code("U", 0, 0)
        return
    lines.append(f"최근 {USAGE_DAYS}일 - 쓴 사람 {len(people)}명")
    for row in people:
        lines.append(f"  {str(row['user_name'] or '-'):<14} {row['events']:>6,}번  {row['days']:>3}일")
    lines.append("무엇을 (횟수 · 사람 · 마지막):")
    used = set()
    for row in actions:
        used.add(row["action"])
        label = usage_log.LABELS.get(row["action"], row["action"])
        lines.append(f"  {label:<16} {row['events']:>6,}번  {row['users']:>3}명  {_ago(row['last'], datetime.now(timezone.utc))}")
    unused = [label for action, label in usage_log.LABELS.items() if action not in used]
    if unused:
        lines.append("안 쓰임: " + ", ".join(unused))
    top = " · ".join(f"{usage_log.LABELS.get(row['action'], row['action'])} {row['events']}"
                     for row in actions[:4])
    report.code("U", len(people), sum(row["events"] for row in people))
    report.note(f"사용 {USAGE_DAYS}일: {len(people)}명 · 많이: {top}"
                + (f" · 안 쓰임 {len(unused)}개" if unused else ""))


def _inventory(report: Report, data_dir: Path, config, lines: List[str]) -> None:
    from . import data_inventory

    inventory = data_inventory.build(data_dir, config)

    def describe(item, indent=""):
        count = "" if item.count is None else f"{item.count}{'+' if item.count_more else ''} {item.count_unit}"
        size = "" if item.size_bytes is None else _mb(item.size_bytes)
        since = f"{_local(item.oldest)}부터" if item.oldest else ""
        keep = "보관 " + _KEEP.get(item.keep, "{}").format(
            _mb(item.keep_value) if item.keep == data_inventory.KEEP_CAPPED else item.keep_value)
        mark = "! 읽지 못함" if item.failed else ""
        lines.append(f"{indent}{item.key.split('.')[-1]:<16} {size:>9} {count:>18} {since:>14}  {keep} {mark}".rstrip())
        for child in item.children:
            describe(child, indent + "  ")

    for item in inventory.items:
        describe(item)
    lines.append(f"합계 {_mb(inventory.total_bytes)}, 가장 오래된 것 {_local(inventory.since) if inventory.since else '-'}")
    by_key = {item.key: item for item in inventory.items}
    audit = by_key.get("data.item.audit")
    runs = next((child for item in inventory.items for child in item.children
                 if child.key == "data.scan.runs"), None)
    report.code("P", None if inventory.total_bytes is None else inventory.total_bytes / 1024 / 1024)
    report.note(f"데이터 폴더 {_mb(inventory.total_bytes)} | 알림 감사 "
                f"{audit.count if audit else '?'}개 {_mb(audit.size_bytes) if audit else ''}"
                f" | 스캔 실행 기록 {runs.count if runs else '?'}줄")


def _qt(report: Report, lines: List[str]) -> None:
    """화면 라이브러리 둘 (PyQt5 · PySide6) 과 PySide6 가 창을 띄우는 데 드는 libxcb-cursor.

    둘 다 **따로 띄운 프로세스** 에서 판을 읽는다 - 한 프로세스에 Qt 5 와 Qt 6 이 함께 올라가면 안 된다."""

    from . import paths, qt

    def probe(binding: str, code: str) -> str:
        if not qt.installed(binding):
            return "없음"
        status, out = _run([sys.executable, "-c", code])
        last = out.splitlines()[-1] if out else ""
        return last if status == 0 and last else f"없음 (exit={status} {last[:80]})"

    pyqt5 = probe("PyQt5", "from PyQt5 import QtCore as c; print(c.PYQT_VERSION_STR, '(Qt ' + c.QT_VERSION_STR + ')')")
    pyside6 = probe("PySide6", "import PySide6, PySide6.QtCore as c; print(PySide6.__version__, '(Qt ' + c.qVersion() + ')')")
    places = ["/usr/lib64", "/usr/lib", "/usr/lib/x86_64-linux-gnu", str(paths.pointer_dir() / "lib"),
              str(Path(__file__).resolve().parent.parent / "lib")]
    places += [part for part in os.environ.get("LD_LIBRARY_PATH", "").split(":") if part]
    cursor = sorted({found for place in places for found in glob.glob(os.path.join(place, "libxcb-cursor.so*"))})
    picked = qt.choose()
    lines.append(f"쓰는 것: {picked or '없음'} (STORAGE_MANAGER_QT={qt.wanted()})")
    lines.append(f"PyQt5: {pyqt5}")
    lines.append(f"PySide6: {pyside6}")
    lines.append(f"libxcb-cursor: {'있음 (' + ', '.join(cursor) + ')' if cursor else '없음'}"
                 + ("" if cursor or pyside6.startswith("없음") else " - PySide6 로 창을 띄우려면 필요"))
    lines.append(f"DISPLAY={os.environ.get('DISPLAY', '')!r}  QT_QPA_PLATFORM={os.environ.get('QT_QPA_PLATFORM', '')!r}")
    report.flag("pyqt5", not pyqt5.startswith("없음"))
    report.flag("xcb", bool(cursor))
    report.flag("pyside6", not pyside6.startswith("없음"))
    report.flag("qt_pyside6", None if picked is None else picked == qt.PYSIDE6)
    report.note(f"Qt: 씀 {picked or '-'} | PyQt5 {pyqt5.split(' ')[0]} | PySide6 {pyside6.split(' ')[0]} | xcb-cursor "
                f"{'있음' if cursor else '없음'}")

def _cron(report: Report, lines: List[str]) -> None:
    from . import cron_status

    status = cron_status.read_status()
    if not status.available:
        lines.append(f"crontab 을 읽지 못함: {status.error}")
        report.note("cron: 모름")
        return
    lines.append(f"수집(15분) 항목: {'있음' if status.collector else '없음'}")
    lines.append(f"야간 스캔 항목: {'있음' if status.nightly else '없음'}")
    lines.append(f"낮 스캔 항목: {'있음' if status.daytime else '없음 - ./setup_cron.csh 를 다시 돌리면 생김'}")
    report.flag("cron_collect", bool(status.collector))
    report.flag("cron_night", bool(status.nightly))
    report.flag("cron_day", bool(status.daytime))
    report.note(f"cron(이 사용자): 수집 {'있음' if status.collector else '없음'}"
                f" · 야간 {'있음' if status.nightly else '없음'}"
                f" · 낮 {'있음' if status.daytime else '없음'}")


def _logs(report: Report, data_dir: Path, lines: List[str]) -> None:
    folder = data_dir / "logs"
    files = sorted(folder.glob("*.log*")) if folder.exists() else []
    if not files:
        lines.append("logs/ 에 기록 없음")
        report.code("E", 0)
        report.code("Q", 0)
        report.code("O", None)
        return
    errors = []
    for log in files:
        try:
            info = log.stat()
        except OSError:
            continue
        lines.append(f"{log.name:<40} {_mb(info.st_size):>8}  고친 때 "
                     f"{_ago(datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(), datetime.now(timezone.utc))}")
        errors += [(log.name, line) for line in _tail_lines(log)
                   if " ERROR " in line or " CRITICAL " in line]
    lines.append(f"ERROR 줄 (꼬리 {LOG_TAIL_BYTES // 1024 // 1024}MB 안): {len(errors)}개, 마지막 8개:")
    for name, line in errors[-8:]:
        lines.append(f"  [{name}] {line[:240]}")
    report.note(f"로그 ERROR {len(errors)}개")
    report.code("E", len(errors))
    _gui_speed(report, files, lines)
    _long_writes(report, files, lines)
    _load_guard(report, data_dir, lines)
    _shift_order(report, files, lines)


# `nightly_scan.SHIFT_LOG` 줄 - "프로젝트 몫 5개 먼저, 그다음 백업 3개 (빈 갈래가 나면 바로)".
_SHIFT = re.compile(r"(프로젝트|백업) 몫 (\d+)개 먼저, 그다음 (?:백업|프로젝트) (\d+)개")


def _shift_order(report: Report, files, lines: List[str]) -> None:
    """밤은 프로젝트 몫, 낮은 백업 몫부터 (판 .13.1) - 마지막 밤 · 낮의 두 몫 크기. 줄 앞 시각으로
    가장 늦은 것. 한 몫뿐이면 그 줄을 남기지 않으므로 'x'."""

    last = {}
    for log in files:
        for line in _tail_lines(log):
            found = _SHIFT.search(line)
            if found is None:
                continue
            first = found.group(1)
            stamp = line[:23]
            if first not in last or stamp >= last[first][0]:
                last[first] = (stamp, int(found.group(2)), int(found.group(3)))
    night, day = last.get("프로젝트"), last.get("백업")
    if night is None and day is None:
        report.code("O", None)
    else:
        report.code("O", *(night[1:] if night else (None, None)), *(day[1:] if day else (None, None)))
    lines.append("")
    lines.append("몫 순서 (밤은 프로젝트, 낮은 백업 먼저):")
    for name, item, first, then in (("밤", night, "프로젝트", "백업"), ("낮", day, "백업", "프로젝트")):
        lines.append(f"  {name}: " + (f"{item[0]} - {first} {item[1]}개 먼저, 그다음 {then} {item[2]}개"
                                      if item else "로그에 없음 (한 몫뿐이었거나 아직 안 돎)"))


def _memo_verify(report: Report, data_dir: Path, config, lines: List[str]) -> None:
    """백업 계정의 폴더 기억(판 .13.3)과 검증별(판 .13.2) - 실기에서 도는지."""

    from . import dir_memo, scan_store

    names = {account.account_id: account.name for account in config.accounts}
    folder = dir_memo.memo_dir(data_dir)
    dbs = sorted(folder.glob("*.db")) if folder.is_dir() else []
    size = 0
    for item in folder.iterdir() if folder.is_dir() else []:
        try:
            size += item.stat().st_size
        except OSError:
            pass
    read_total = reused_total = 0
    counted = False
    lines.append(f"폴더 기억: 계정 {len(dbs)}개 · {_mb(size)}")
    for db in dbs:
        name = names.get(db.stem, db.stem)
        try:
            with read_only(db) as conn:
                row = conn.execute("SELECT generation, read_dirs, reused_dirs FROM passes "
                                   "ORDER BY generation DESC LIMIT 1").fetchone()
        except (sqlite3.Error, OSError) as exc:
            lines.append(f"  {name}: 읽지 못함 ({exc})")
            continue
        if row is None:
            lines.append(f"  {name}: 아직 바퀴 기록 없음")
            continue
        read, reused = int(row["read_dirs"]), int(row["reused_dirs"])
        counted = True
        read_total += read
        reused_total += reused
        share = f"{100.0 * reused / (read + reused):.0f}%" if read + reused else "-"
        lines.append(f"  {name}: 바퀴 {row['generation']} - 다시 읽음 {read} · 그대로 {reused} ({share})")
    share = 100.0 * reused_total / (read_total + reused_total) if read_total + reused_total else None
    report.code("W", len(dbs), None if share is None else round(share), size / 1024 / 1024)
    if counted:
        lines.append(f"  합: 다시 읽음 {read_total} · 그대로 {reused_total}")
    if dbs:
        report.note(f"폴더 기억: 백업 계정 {len(dbs)}개, 마지막 바퀴 그대로 "
                    + (f"{share:.0f}%" if share is not None else "-"))

    logs = results = with_any = doing = 0
    with read_only(scan_store.db_path(data_dir)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "baseline_verify_files" not in tables:
            lines.append("검증별: 표가 아직 없음 (판 .13.2 뒤 첫 스캔 전)")
            report.code("V", None)
            return
        states = scan_store.account_states(conn)
        for account in config.accounts:
            state = states.get(account.account_id)
            last = state.last_completed_generation if state is not None else None
            if last:
                counts = {row[0]: row[1] for row in conn.execute(
                    "SELECT role, COUNT(*) FROM baseline_verify_files WHERE account_id = ? AND generation = ? "
                    "GROUP BY role", (account.account_id, last))}
                logs += counts.get("log", 0)
                results += counts.get("result", 0)
                with_any += 1 if counts else 0
            doing += conn.execute(
                "SELECT COUNT(*) FROM baseline_verify_files WHERE account_id = ? AND generation > ?",
                (account.account_id, last or 0)).fetchone()[0]
    lines.append(f"검증별 (끝난 바퀴): 로그 {logs} · 결과 {results} · 있는 계정 {with_any}"
                 f" · 하는 중 바퀴에서 모은 줄 {doing}")
    report.code("V", logs, results, doing)


def _load_guard(report: Report, data_dir: Path, lines: List[str]) -> None:
    """부하 안전장치가 한 일 (`loadguard` 기록 파일, 모든 장비, 7일) - 멈춤 · 낮춤 · 가장 낮게 · 남의 부하로 쉼.

    자주 멈추거나 낮췄으면 세기를 처음부터 낮춰 두는 편이 낫다 (세기 창)."""

    from . import loadguard

    events = loadguard.read_events(data_dir, days=GUARD_DAYS)
    tallies = loadguard.tally(events)
    holds = sum(item.holds for item in tallies.values())
    downs = sum(item.downs for item in tallies.values())
    waits = sum(item.waits for item in tallies.values())
    lowest = min((item.lowest for item in tallies.values() if item.lowest), key=loadguard.weight, default="")
    lines.append("")
    lines.append(f"부하 안전장치 {GUARD_DAYS}일: 멈춤 {holds}번 · 낮춤 {downs}번 · 남의 부하로 쉼 {waits}번"
                 + (f" · 가장 낮게 {lowest}" if lowest else ""))
    for mode, item in sorted(tallies.items()):
        name = loadguard.MODE_NAMES.get(mode, mode)
        lines.append(f"  {name}: 멈춤 {item.holds} · 낮춤 {item.downs} · 처음 {item.top or '?'}"
                     + (f" · 가장 낮게 {item.lowest}" if item.lowest else ""))
    for event in events[-8:]:
        lines.append(f"  {loadguard.event_text(event)[:240]}")
    report.code("Q", holds, downs, lowest or None, waits)
    if holds or downs:
        report.note(f"부하 안전장치 {GUARD_DAYS}일 - 멈춤 {holds}번 · 낮춤 {downs}번"
                    + (f" (가장 낮게 {lowest})" if lowest else ""))


# `diagnose` 에서 묶은 읽기가 쥔 자리 앞에 붙는 말 (`sqlite_db.LONG_READ_PREFIX`).
READ_TAG = "읽기 · "


def _long_writes(report: Report, files, lines: List[str]) -> None:
    """쓰기 잠금을 오래 쥔 자리 (`sqlite_db.LONG_WRITE_PREFIX` 줄) - 수집기가 '스캔 DB 가 잠겨'
    서버 부하 표본을 건너뛰는 까닭을 찾는다. 남의 쓰기가 포기하는 시간을 넘긴 자리는 맨 위 요약에도."""

    from .sqlite_db import (CONNECT_TIMEOUT_SECONDS, LONG_READ_PREFIX, LONG_WRITE_PREFIX,
                            LONG_WRITE_SECONDS)

    places: dict = {}
    for log in files:
        for line in _tail_lines(log):
            # 묶은 읽기(`read_snapshot`)도 DELETE 저널에서는 남의 쓰기를 막는다 - 같이 세되 '읽기'.
            prefix = next((p for p in (LONG_WRITE_PREFIX, LONG_READ_PREFIX) if p in line), None)
            if prefix is None:
                continue
            parts = line.split(prefix, 1)[1].strip().split(" - ")
            try:
                seconds = float(parts[0].split("초", 1)[0])
            except ValueError:
                continue
            at = " - ".join(parts[1:]).split(" (", 1)[0] if len(parts) > 1 else "?"
            if prefix == LONG_READ_PREFIX:
                at = READ_TAG + at
            total, count, longest = places.get(at, (0.0, 0, 0.0))
            places[at] = (total + seconds, count + 1, max(longest, seconds))
    held = sum(count for _total, count, _longest in places.values())
    lines.append("")
    lines.append(f"쓰기 잠금을 {LONG_WRITE_SECONDS:.0f}초 넘게 쥔 것 (읽기 묶음 포함): {held}번")
    for at, (total, count, longest) in sorted(places.items(), key=lambda kv: -kv[1][0])[:8]:
        lines.append(f"  {count}번 합 {total:.0f}초 (가장 긴 것 {longest:.1f}초) - {at[:200]}")
    ranked = sorted(places.items(), key=lambda kv: -kv[1][0])
    report.code("K", held, *([max(longest for _total, _count, longest in places.values())]
                             + [_write_site(at) for at, _ in ranked[:2]] if places else []))
    blocking = [(longest, at) for at, (_total, _count, longest) in places.items()
                if longest >= CONNECT_TIMEOUT_SECONDS]
    if blocking:
        longest, at = max(blocking)
        kind = "읽기 잠금" if at.startswith(READ_TAG) else "쓰기 잠금"
        report.note(f"! {kind} {longest:.0f}초 - {at[:160]} (남의 쓰기는 "
                    f"{CONNECT_TIMEOUT_SECONDS}초 기다리다 포기)")


def _gui_speed(report: Report, files, lines: List[str]) -> None:
    """창이 뜨기까지 걸린 시간과 화면이 멈춘 자리 (`gui.stall_watch` 가 남긴 줄)."""

    from .applog import CRASH_PREFIX
    from .gui.stall_watch import FROZEN_MARK, STALL_PREFIX, STARTUP_PREFIX

    startup, stalls, crashes = [], [], []
    frozen = 0
    notes: dict = {}   # 자리 -> 마지막 곁들임 (`| 표본 … · 처음 …`, `| 다른 일: …`)
    for log in files:
        if not log.name.startswith("gui"):
            continue
        for line in _tail_lines(log):
            if STARTUP_PREFIX in line:
                startup.append(line.split(STARTUP_PREFIX, 1)[1].strip())
            elif CRASH_PREFIX in line:
                # 창이 세그폴트처럼 통째로 죽은 자리 - 다음 시작이 남긴다 (`applog.catch_crashes`)
                crashes.append(line.split(CRASH_PREFIX, 1)[1].strip())
            elif STALL_PREFIX in line:
                text = line.split(STALL_PREFIX, 1)[1].strip()
                try:
                    seconds = float(text.split("초", 1)[0])
                except ValueError:
                    continue
                # 자리 뒤 `| …` 는 곁들임이다 - 자리끼리 모을 때는 뗀다.
                head, _sep, rest = text.partition(" - ")
                at, _bar, note = (rest or text).partition(" | ")
                at = at.strip()
                stalls.append((seconds, at))
                if note:
                    notes[at] = note.strip()
                if FROZEN_MARK in head:
                    frozen += 1
    lines.append("")
    lines.append(f"창 시작 (최근 6줄): {len(startup)}줄")
    for line in startup[-6:]:
        lines.append(f"  {line[:200]}")
    lines.append(f"화면 멈춤 (1초 넘게): {len(stalls)}번")
    places: dict = {}
    for seconds, at in stalls:
        total, count, longest = places.get(at, (0.0, 0, 0.0))
        places[at] = (total + seconds, count + 1, max(longest, seconds))
    for at, (total, count, longest) in sorted(places.items(), key=lambda kv: -kv[1][0])[:8]:
        lines.append(f"  {count}번 합 {total:.0f}초 (가장 긴 것 {longest:.1f}초) - {at[:200]}")
        if at in notes:
            lines.append(f"      | {notes[at][:240]}")
    if frozen:
        lines.append(f"  그 가운데 프로세스가 통째로 멈춘 것 {frozen}번 (화면 코드 밖 - GIL·스왑·NFS)")
    lines.append(f"창 비정상 종료 (세그폴트 등): {len(crashes)}번")
    for text in crashes[-3:]:
        lines.append(f"  {text[:240]}")
    seconds = [float(match.group(1)) for match in
               (re.search(r"([\d.]+)초\s*$", line) for line in startup[-6:]) if match]
    report.code("A", *([seconds[-1], max(seconds)] if seconds else [None]))
    ranked = sorted(places.items(), key=lambda kv: -kv[1][0])
    report.code("M", len(stalls), *([max(s for s, _ in stalls)] + [_stall_site(at) for at, _ in ranked[:2]]
                                    if stalls else []))
    if startup:
        report.note("창 시작: " + " / ".join(startup[-3:]))
    if stalls:
        worst = max(places.items(), key=lambda kv: kv[1][0])
        report.note(f"! 화면 멈춤 {len(stalls)}번, 가장 긴 것 {max(s for s, _ in stalls):.1f}초"
                    f" - 가장 많이 멈춘 자리: {worst[0][:160]}")
    if frozen:
        report.note(f"! 화면 멈춤 가운데 {frozen}번은 프로세스가 통째로 멈췄습니다 - 화면 코드가 "
                    f"아니라 GIL·스왑·NFS 쪽")
    if crashes:
        report.note(f"! 창이 비정상으로 끝난 것 {len(crashes)}번 - 마지막: {crashes[-1][:160]}")


# -- 진단 코드 (2026-12-06) -----------------------------------------------------
#
# 파일을 꺼낼 수 없고 요약 문장을 옮겨 적기도 버겁다 - 요약의 수만 `[SM …]` 경고 코드처럼
# 몇 글자로. 칸마다 글자 하나 + 값을 '-' 로 잇는다 (`C3.2-15-1`). 모르는 값은 x.
# 값의 종류: n 수, site 자리(다섯 글자 - `feedback.site_code`, 파일:줄), state 야간 결과
# 글자, items 걸린 상태 항목 글자, flags 0/1/? 줄 (`FLAGS` 차례), parts 절 번호.

CODE_TITLE = "진단 코드 (파일을 못 꺼내면 이 두 줄만 옮겨 쳐 주세요)"
CODE_FIELDS: Dict[str, Tuple[str, List[Tuple[str, str]]]] = {
    "S": ("상태", [("가장 나쁜 것 (0 정상 · 1 주의 · 2 문제 · 9 DB 없음)", "n"),
                  ("걸린 항목", "items")]),
    "C": ("수집 한 바퀴", [("초", "n"), ("간격 분", "n"), ("서버 부하 표본 저장 (1 됨)", "n")]),
    "L": ("서버 부하 표본 7일", [("수집기 (기대 약 672)", "n"), ("스캔", "n"),
                              ("마지막 표본 몇 시간 전", "n")]),
    "N": ("야간 마지막 실행", [("결과", "state"), ("걸린 시간 h", "n"), ("시간당 디렉터리", "n"),
                           ("CPU 평균 %", "n"), ("CPU 최고 %", "n")]),
    "Q": ("부하 안전장치 7일 (기록 파일)", [("멈춤 번", "n"), ("낮춤 번", "n"), ("가장 낮게 (갈래x스레드)", "n"),
                                      ("남의 부하로 쉼 번", "n")]),
    "B": ("스캔 바퀴", [("끝", "n"), ("남음", "n"), ("못 봄", "n"), ("남은 것 중 백업 계정", "n")]),
    "E": ("로그 ERROR 줄", [("개수", "n")]),
    "K": ("쓰기 잠금을 오래 쥠", [("번", "n"), ("가장 긴 초", "n"), ("자리 (합이 큰 차례)", "site"),
                              ("자리", "site")]),
    "M": ("화면 멈춤", [("번", "n"), ("가장 긴 초", "n"), ("자리 (합이 큰 차례)", "site"),
                     ("자리", "site")]),
    "G": ("이름 목록", [("켠 계정", "n"), ("목록 있음", "n"), ("크기 MB", "n"), ("잇기 합계 초", "n")]),
    # 판 .13.1 ~ .13.3 을 실기에서 보려고 (2026-12-13) - 로그 · 폴더 기억 · 스캔 DB 에서.
    "O": ("몫 순서 (로그의 마지막 밤 · 낮)", [("밤 - 프로젝트 먼저", "n"), ("밤 - 그다음 백업", "n"),
                                       ("낮 - 백업 먼저", "n"), ("낮 - 그다음 프로젝트", "n")]),
    "W": ("폴더 기억 (백업 계정)", [("기억 있는 계정", "n"), ("마지막 바퀴 그대로 % (다시 안 읽음)", "n"),
                               ("크기 MB", "n")]),
    "V": ("검증별 (DRC · LVS 로그와 결과)", [("끝난 바퀴 로그", "n"), ("끝난 바퀴 결과", "n"),
                                       ("하는 중 바퀴에서 모은 줄", "n")]),
    "H": ("창의 홈 읽기", [("결과 파일에서 번", "n"), ("5초 넘게 DB 에서 번", "n")]),
    "A": ("창 시작", [("마지막 초", "n"), ("최근 6번 중 가장 긴 초", "n")]),
    "F": ("되나 (1 됨 · 0 안 됨 · ? 모름)", [("차례대로", "flags")]),
    "U": (f"사용 {USAGE_DAYS}일", [("사람", "n"), ("기록 수", "n")]),
    "P": ("데이터 폴더", [("크기 MB", "n")]),
    "T": ("점검", [("걸린 초", "n")]),
    "R": ("읽지 못한 절", [("절 번호 (0 = 없음)", "parts")]),
}
# 앞 줄이 먼저 볼 것 - 둘 다 옮기기 어려우면 앞 줄만 받아도 된다.
CODE_LINES = ("SCLNQBEKM", "GHAOWVFUPTR")
FLAGS = [("df", "df 한 번 묻기"), ("home", "홈 결과 파일 정상"), ("home_read", "홈 파일 남이 읽기"),
         ("scan_view", "상세 스캔 결과 파일 정상"), ("cron_collect", "cron 수집"),
         ("cron_night", "cron 야간"), ("cron_day", "cron 낮"), ("xcb", "libxcb-cursor"),
         ("pyqt5", "PyQt5"), ("pyside6", "PySide6"), ("qt_pyside6", "쓰는 것 PySide6 (아니면 PyQt5)")]
STATUS_LETTERS = {"data_dir": ("d", "데이터 폴더"), "accounts": ("a", "계정"),
                  "summaries": ("s", "스캔 탭 요약"), "collect": ("c", "마지막 수집"),
                  "cycle_time": ("t", "수집 걸린 시간"), "home": ("h", "홈 결과 파일"),
                  "scan_view": ("v", "상세 스캔 결과 파일"), "scan": ("n", "야간 스캔"),
                  "db": ("b", "DB 크기"), "version": ("p", "판"),
                  "share": ("o", "공용 읽기")}
RUN_LETTERS = {"completed": "c", "paused": "p", "stopped": "s", "error": "e"}
RUN_NAMES = {"c": "끝", "p": "쉼 (시간이 다 됨)", "s": "멈춤", "e": "오류", "r": "도는 중"}
_DIAGNOSIS = re.compile(r"(?<![A-Za-z0-9])D\d{4}\.\d+(?![\d.])", re.IGNORECASE)


def _code_value(value) -> str:
    if value is None:
        return "x"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if abs(value) >= 100:
            return f"{value:.0f}"
        text = f"{value:.1f}"
        return text[:-2] if text.endswith(".0") else text
    return str(value).replace("-", "").replace(" ", "") or "x"


def _flag_char(value: Optional[bool]) -> str:
    return "?" if value is None else "1" if value else "0"


def _rel_for_module(module: str) -> Optional[str]:
    """`scan_store.checkpoints` -> `smvwp/scan_store/checkpoints.py` (없으면 None)."""

    stem = module.replace(".", "/")
    for rel in (f"smvwp/{stem}.py", f"smvwp/{stem}/__init__.py", f"{stem}.py"):
        if (feedback.APP_ROOT / rel).is_file():
            return rel
    return None


@functools.lru_cache(maxsize=None)
def _rel_for_basename(name: str) -> Optional[str]:
    """화면 멈춤은 파일 이름만 남긴다 (`stall_watch.where`) - 앱 폴더에서 찾는다."""

    root = feedback.APP_ROOT
    found = sorted(path.relative_to(root).as_posix()
                   for path in [root / name] + list((root / "smvwp").rglob(name)) if path.is_file())
    return found[0] if found else None


def _write_site(at: str) -> str:
    """`scan - nightly_scan._process_account:812` -> 다섯 글자 (`sqlite_db._caller`)."""

    match = re.fullmatch(r"([\w.]+)\.\w+:(\d+)", at.rsplit(" - ", 1)[-1].strip())
    rel = _rel_for_module(match.group(1)) if match else None
    return feedback.site_code(rel, int(match.group(2))) if rel else "x"


def _stall_site(at: str) -> str:
    """`files_page.py:100 show_files < ...` -> 다섯 글자 (가장 안쪽 자리)."""

    match = re.match(r"([\w.]+\.py):(\d+)", at.split(" < ", 1)[0].strip())
    rel = _rel_for_basename(match.group(1)) if match else None
    return feedback.site_code(rel, int(match.group(2))) if rel else "x"


def code_lines_in(text: str) -> List[str]:
    """보고서 글에서 진단 코드 줄만."""

    return [line.strip() for line in text.splitlines() if line.strip().startswith("SM D")]


def code_band(codes: List[str], color: bool = False) -> List[str]:
    """터미널 맨 끝에 찍는 띠 - 경고 코드의 '넘겨 주세요' 띠와 같은 모양."""

    if not codes:
        return []
    out = [feedback.RULE,
           "★ 파일을 못 꺼내면 ★  아래 두 줄(SM D…)만 옮겨 쳐 주세요 - 어려우면 첫 줄만"]
    for line in codes:
        middle = f"  ▶▶  {line}  ◀◀"
        out.append(f"{feedback.COLORS['W']}{middle}{feedback.RESET}" if color else middle)
    out.append(feedback.RULE)
    return out


def is_code(text: str) -> bool:
    return bool(_DIAGNOSIS.search(text))


def decode_code(text: str, places: Callable[[str], List[str]]) -> List[str]:
    """`SM D…` 한 줄을 칸마다 풀어 말한다 (`smvwp_cli.py fb`). `places(다섯 글자)` 는 소스 줄."""

    out: List[str] = []
    seen = set()
    for token in re.split(r"[\s\[\]▶◀]+", text):
        if not token or token.upper() == "SM":
            continue
        letter, rest = token[0].upper(), token[1:]
        if letter == "D" and re.fullmatch(r"\d{4}\.\d+", rest):
            out.append(f"{token}: 진단 코드 - 판 20xx.{rest[:2]}.{rest[2:4]}.{rest.split('.', 1)[1]}")
            continue
        if letter not in CODE_FIELDS:
            out.append(f"  {token}: ?")
            continue
        seen.add(letter)
        title, labels = CODE_FIELDS[letter]
        values = rest.split("-") if rest else []
        out.append(f"{letter} {title}")
        for position, value in enumerate(values):
            label, kind = labels[min(position, len(labels) - 1)]
            if kind == "parts":
                out.append(f"  {label}: {', '.join(values)}")
                break
            if value.lower() in ("x", ""):
                out.append(f"  {label}: 모름")
            elif kind == "site":
                out.append(f"  {label}:")
                out += places(value)
            elif kind == "state":
                out.append(f"  {label}: {RUN_NAMES.get(value.lower(), value + ' ?')}")
            elif kind == "items":
                names = {code: name for code, name in STATUS_LETTERS.values()}
                out.append(f"  {label}: " + ", ".join(names.get(ch, ch + " ?") for ch in value.lower()))
            elif kind == "flags":
                words = {"1": "됨", "0": "안 됨", "?": "모름"}
                for (_name, flag_label), ch in zip(FLAGS, value):
                    out.append(f"  {flag_label}: {words.get(ch, ch + ' ?')}")
            else:
                out.append(f"  {label}: {value}")
    for letters in CODE_LINES:
        missing = [letter for letter in letters if letter not in seen]
        if missing and len(missing) < len(letters):
            out.append(f"(이 줄에 없는 칸: {' '.join(missing)} - 그 절을 읽지 못했거나 옮기다 빠짐)")
    return out


# -- 묶기 ---------------------------------------------------------------------

def build(data_dir: Path, config, progress: Optional[Callable[[str], None]] = None,
          tick_seconds: float = TICK_SECONDS) -> str:
    """보고서 글 전체. 읽기만 한다. `progress` 가 있으면 절마다 진행 한 줄을 넘긴다."""

    data_dir = Path(data_dir)
    steps = [
        ("장비·파이썬", lambda lines: _machine(report, data_dir, lines)),
        ("상태 (smvwp_cli.py status 와 같음)",
         lambda lines: _status(report, data_dir, config, lines)),
        ("수집 한 바퀴가 쓴 시간", lambda lines: _cycle(report, data_dir, config, lines)),
        ("df 한 번 묻기 (--output)", lambda lines: _df(report, config, lines)),
        ("홈 결과 파일", lambda lines: _home(report, data_dir, config, lines)),
        ("야간 스캔 - 최근 실행과 다음 순서",
         lambda lines: _night(report, data_dir, config, lines)),
        ("폴더 기억 · 검증별 (백업 계정 · DRC/LVS)",
         lambda lines: _memo_verify(report, data_dir, config, lines)),
        ("이름 목록 (이름 검색 - 크기 순회가 남김)",
         lambda lines: _search(report, data_dir, config, lines)),
        ("서버 부하 표본", lambda lines: _server_load(report, data_dir, lines)),
        (f"사용 기록 (최근 {USAGE_DAYS}일, 무엇이 실제로 쓰이나)",
         lambda lines: _usage(report, data_dir, lines)),
        ("데이터 폴더에 쌓인 것 (보관 기간 정하기용)",
         lambda lines: _inventory(report, data_dir, config, lines)),
        ("화면 라이브러리 (PyQt5 / PySide6)", lambda lines: _qt(report, lines)),
        ("cron", lambda lines: _cron(report, lines)),
        ("로그", lambda lines: _logs(report, data_dir, lines)),
    ]
    report = Report(progress, total=len(steps), tick_seconds=tick_seconds)
    for title, fill in steps:
        report.section(title, fill)
    report.timing_note()
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    return report.render(f"##### Storage Manager VWP 실기 점검 ({stamp}) #####")


def default_report_path(folder: Optional[Path] = None) -> Path:
    host = socket.gethostname().split(".")[0] or "host"
    name = f"smvwp_check_{host}_{datetime.now().strftime('%Y%m%d_%H%M')}.txt"
    return Path(folder or Path.cwd()) / name


def write(text: str, path: Path) -> Path:
    """보고서를 쓴다. 지금 폴더에 못 쓰면 집 폴더에."""

    try:
        path.write_text(text, encoding="utf-8")
        return path
    except OSError:
        fallback = Path.home() / path.name
        fallback.write_text(text, encoding="utf-8")
        return fallback
