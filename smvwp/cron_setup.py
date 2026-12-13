"""cron 걸기 · 내리기 · 보기 - 지금 상태, 돌고 있는 것, 바꿀 것을 보여 주고 바로 바꾼다.

`setup_cron.csh` 가 부른다 (`smvwp_cli.py cron`). 예전에는 csh 가 줄을 만들어 말없이 갈아
끼웠다 - 무엇이 걸려 있었고, 지금 무엇이 돌고 있고, 무엇이 무엇으로 바뀌는지 알 수 없었다
(2026-12-08 사용자 요청). 이제 넷을 차례로 보인다:

1. 지금 이 계정의 crontab 에 걸린 우리 줄 셋 (다른 줄은 세기만 하고 건드리지 않는다)
2. 지금 돌고 있는 수집 · 상세 스캔 - 상세 스캔은 잠금 파일로(어느 장비든), 나머지는 이 장비의
   `ps` 로. 옛 판인지도 (잠금의 판, 프로세스가 뜬 때와 지금 파일의 시각, 앱 폴더)
3. 줄마다 그대로 / 바꿈(지금 -> 새로) / 새로 등록 / 지움
4. 돌고 있는 것을 어떻게 하나 - cron 이 띄워 돌던 상세 스캔과 옛 판 스캔은 **안전 중지
   요청** (kill 하지 않는다 - `scan_lock`). 사람이 창 · 터미널에서 연 이 판의 스캔과 곧 끝나는
   수집은 그대로

그리고 한 번에 끝까지 간다 (2026-12-09 사용자 요청 - "setup_cron.csh 만 실행하면 이전 crontab
조회해서 멈추게 하고 재기동까지 한 번에, 선택권 없이"): 새 줄을 쓰고 -> 멈춘 스캔이 잠금을 놓을
때까지 기다리고(`wait_for_stop`) -> 업데이트 뒤 준비(`prepare`) -> 멈춘 스캔을 새 판으로 다시
띄운다(`restart_key` · `job_command` · `launch`). 묻지 않는다 - 걸기는 관리자만이라 그 사람이
돌린 것이 곧 뜻이다.

우리 줄은 줄 끝의 표식 주석(`cron_status` 의 `*_MARKER`)으로 찾는다. 줄의 꼴은 예전 csh 와
글자까지 같다 - 같은 자리에 다시 걸면 '그대로' 로 나온다.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import cron_status

KEYS = ("collector", "nightly", "daytime")
MARKERS: Dict[str, str] = dict(cron_status.ENTRY_MARKERS)
NAMES = {"collector": "15분 수집", "nightly": "밤 상세 스캔", "daytime": "낮 상세 스캔"}
SCHEDULES = {"collector": "*/15 * * * *", "nightly": "0 22 * * *", "daytime": "15 6-21 * * *"}
COMMANDS = {"collector": "collect", "nightly": "scan", "daytime": "scan --daytime"}
LOGS = {"collector": "collector_cron.log", "nightly": "nightly_scan_cron.log",
        "daytime": "daytime_scan_cron.log"}

# 줄마다의 바뀜.
SAME, CHANGE, ADD, REMOVE, NONE = "same", "change", "add", "remove", "none"
KIND_TEXT = {SAME: "그대로", CHANGE: "바꿈", ADD: "새로 등록", REMOVE: "지움", NONE: "없음 (그대로)"}

# cron 줄이 띄운 상세 스캔 (`scan_lock` 의 triggered_by) - 밤 줄 `scan` 은 cron, 낮 줄은 daytime.
# 창(gui) · 터미널(terminal)에서 사람이 연 것은 cron 을 바꿔도 그대로 둔다.
CRON_TRIGGERS = ("cron", "daytime")

TIMEOUT_SECONDS = 10.0
NAME_WIDTH = 14

# 안전 중지를 건 스캔이 멈추기를 기다리는 시간 · 들여다보는 간격 · 진행을 알리는 간격. 걷던
# 폴더는 몇 초 안에 접지만(`walker.STOP_CHECK_SECONDS`), 마무리(요약 · 헬스체크 · 보고서)와 `du`
# 엔진(디렉터리를 마저 끝냄)은 더 걸릴 수 있다. 다 못 기다리면 다시 띄운 스캔이 잠금을
# 오래 기다리며(`RESTART_LONG_WAIT_SECONDS`) 이어받는다 - 그날 밤을 잃지 않게.
STOP_WAIT_SECONDS = 15 * 60
STOP_POLL_SECONDS = 5.0
STOP_TELL_SECONDS = 30.0
RESTART_WAIT_SECONDS = 10 * 60
RESTART_LONG_WAIT_SECONDS = 2 * 60 * 60
# 다시 띄운 스캔이 잠금을 쥐었는지 지켜보는 시간.
START_CHECK_SECONDS = 20.0
# 우리가 건 안전 중지의 표시 (`scan_lock.request_stop(by=)`) - 다음 실행이 시작하면 지워진다.
# 남아 있으면 지난 setup_cron 이 멈춘 스캔이 다시 뜨지 않은 것 (2026-12-09 실기: 준비가 터져
# 다시 띄우기까지 못 갔다) - 이번에 다시 띄운다.
SETUP_CRON_BY = "setup_cron"
# 잠금을 놓은 뒤에도 마무리(요약 · 헬스체크 · 보고서 - 스캔 DB 에 쓴다)를 하고 끝나는 프로세스.
# 이것이 끝날 때까지 기다려야 준비가 그 쓰기와 부딪치지 않는다. 창(gui)에서 돈 스캔은 창이
# 떠 있는 한 프로세스가 살아 있으므로 기다리지 않는다.
EXITING_TRIGGERS = ("cron", "daytime", "terminal")


class CronSetupError(Exception):
    pass


# -- 새 줄 ------------------------------------------------------------------

def nice_prefix(which: Callable[[str], Optional[str]] = shutil.which) -> str:
    """스캔 줄 앞에 붙일 `nice` · `ionice` - 장비에 있을 때만 (없는 것을 붙이면 줄이 통째로 실패)."""

    prefix = ""
    if which("nice"):
        prefix += "nice -n 10 "
    if which("ionice"):
        prefix += "ionice -c2 -n7 "
    return prefix


def desired_lines(python_bin: str, app_dir: str, data_dir: str, collector_only: bool = False,
                  prefix: Optional[str] = None) -> Dict[str, str]:
    """걸 줄 (표식까지) - 열쇠마다. `collector_only` 면 밤 · 낮 줄은 빈 글 (지운다)."""

    prefix = nice_prefix() if prefix is None else prefix
    lines = {}
    for key in KEYS:
        if collector_only and key != "collector":
            lines[key] = ""
            continue
        lines[key] = (f"{SCHEDULES[key]} {job_command(key, python_bin, app_dir, data_dir, prefix)} "
                      f"{MARKERS[key]}")
    return lines


def job_command(key: str, python_bin: str, app_dir: str, data_dir: str, prefix: str = "",
                wait_lock: Optional[float] = None) -> str:
    """cron 줄의 명령 부분 (때 · 표식 빼고). 다시 띄울 때도 이것 - cron 이 띄우는 것과 같게.

    `wait_lock` 이면 잠금이 비기를 그만큼 기다린다 (`scan --wait-lock`, 다시 띄울 때만)."""

    lead = "" if key == "collector" else prefix
    wait = f" --wait-lock {int(wait_lock)}" if wait_lock is not None else ""
    return (f"{lead}{python_bin} {app_dir}/smvwp_cli.py {COMMANDS[key]}{wait} "
            f"--data-dir {data_dir} >> {data_dir}/logs/{LOGS[key]} 2>&1")


# -- 지금 crontab -------------------------------------------------------------

@dataclass
class Crontab:
    lines: List[str] = field(default_factory=list)
    ok: bool = True
    error: str = ""

    def ours(self, key: str) -> List[str]:
        return [line for line in self.lines if MARKERS[key] in line]

    def others(self) -> List[str]:
        return [line for line in self.lines
                if line.strip() and not any(marker in line for marker in MARKERS.values())]


def read_crontab(runner=None) -> Crontab:
    """`crontab -l`. 없으면('no crontab for ...') 빈 것. 그 밖의 실패는 `ok=False` - 그때는
    쓰지 않는다 (읽지 못한 남의 줄을 지우게 된다)."""

    run = runner or subprocess.run
    try:
        proc = run(["crontab", "-l"], capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except FileNotFoundError:
        return Crontab(ok=False, error="crontab 명령이 없습니다")
    except (OSError, subprocess.SubprocessError) as exc:
        return Crontab(ok=False, error=str(exc))
    if proc.returncode == 0:
        return Crontab(lines=(proc.stdout or "").splitlines())
    message = (proc.stderr or "").strip()
    if "no crontab" in message.lower():
        return Crontab()
    return Crontab(ok=False, error=message or f"exit={proc.returncode}")


def write_crontab(text: str, runner=None) -> None:
    run = runner or subprocess.run
    try:
        proc = run(["crontab", "-"], input=text, capture_output=True, text=True,
                   timeout=TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CronSetupError(f"crontab 을 쓰지 못했습니다: {exc}") from exc
    if proc.returncode != 0:
        raise CronSetupError("crontab 을 쓰지 못했습니다: "
                             + ((proc.stderr or "").strip() or f"exit={proc.returncode}"))


def new_crontab(current: Crontab, desired: Dict[str, str]) -> str:
    """남의 줄은 그대로, 우리 줄(꺼 둔 것까지)은 빼고 새 줄을 끝에."""

    kept = [line for line in current.lines
            if not any(marker in line for marker in MARKERS.values())]
    added = [desired[key] for key in KEYS if desired.get(key)]
    return "\n".join(kept + added) + "\n"


# -- 돌고 있는 것 -------------------------------------------------------------

@dataclass
class Process:
    """이 장비의 `smvwp_cli.py collect|scan` 프로세스 하나."""

    pid: int
    user: str
    seconds: int
    args: str

    @property
    def what(self) -> str:
        return "collect" if re.search(r"smvwp_cli\.py\s+collect\b", self.args) else "scan"

    @property
    def app_dir(self) -> str:
        found = re.search(r"(\S+)/smvwp_cli\.py", self.args)
        return found.group(1) if found else ""


_CLI_RUN = re.compile(r"smvwp_cli\.py\s+(collect|scan)\b")


def running_processes(runner=None, own_pid: Optional[int] = None) -> List[Process]:
    """이 장비에서 도는 수집 · 상세 스캔 (`ps`). 못 읽으면(윈도 등) 빈 목록."""

    run = runner or subprocess.run
    own = os.getpid() if own_pid is None else own_pid
    try:
        proc = run(["ps", "-eo", "pid=,user:32=,etimes=,args="], capture_output=True, text=True,
                   timeout=TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4 or not _CLI_RUN.search(parts[3]):
            continue
        try:
            pid, seconds = int(parts[0]), int(parts[2])
        except ValueError:
            continue
        if pid != own:
            found.append(Process(pid=pid, user=parts[1], seconds=seconds, args=parts[3]))
    return found


def code_time(app_dir: Path) -> Optional[float]:
    """지금 앱 파일이 놓인 때 (`smvwp/__init__.py` 의 시각) - 이보다 먼저 뜬 프로세스는 옛 코드다."""

    try:
        return (Path(app_dir) / "smvwp" / "__init__.py").stat().st_mtime
    except OSError:
        return None


def process_is_old(process: Process, app_dir: str, code_mtime: Optional[float],
                   now: Optional[float] = None) -> str:
    """옛 코드로 도는가 - 까닭 한 마디, 아니면 빈 글."""

    if process.app_dir and os.path.normpath(process.app_dir) != os.path.normpath(app_dir):
        return f"다른 앱 폴더 {process.app_dir}"
    now = time.time() if now is None else now
    if code_mtime is not None and now - process.seconds < code_mtime - 1:
        return "지금 파일을 놓기 전에 떠서 옛 코드로 돎"
    return ""


def lock_is_old(info, version: str, app_dir: str) -> str:
    """잠금을 쥔 상세 스캔이 옛 판인가 - 까닭 한 마디, 아니면 빈 글."""

    if not getattr(info, "version", ""):
        return "판이 적히지 않은 잠금"
    if info.version != version:
        return f"판 {info.version}"
    if info.app_dir and os.path.normpath(info.app_dir) != os.path.normpath(app_dir):
        return f"다른 앱 폴더 {info.app_dir}"
    return ""


# -- 계획 ------------------------------------------------------------------

@dataclass
class Change:
    key: str
    old: List[str]
    new: str

    @property
    def kind(self) -> str:
        if not self.new:
            return REMOVE if self.old else NONE
        if not self.old:
            return ADD
        if self.old == [self.new]:
            return SAME
        return CHANGE


@dataclass
class Plan:
    action: str                       # install / remove / show
    crontab: Crontab
    changes: List[Change]
    processes: List[Process] = field(default_factory=list)
    scan_lock: object = None          # `scan_lock.LockInfo` - 살아 있는 잠금일 때만
    scan_old: str = ""                # 잠금을 쥔 스캔이 옛 판인 까닭
    scan_from_cron: bool = False      # 잠금을 쥔 스캔이 cron 줄이 띄운 것인가
    stop_scan: bool = False           # 안전 중지를 요청할 것인가
    resume_run: str = ""              # 지난 setup_cron 이 멈추고 다시 띄우지 못한 실행
    can_stop: bool = True             # 관리자가 아니면 못 한다
    old_procs: Dict[int, str] = field(default_factory=dict)

    @property
    def changes_crontab(self) -> bool:
        return any(change.kind in (CHANGE, ADD, REMOVE) for change in self.changes)

    @property
    def has_work(self) -> bool:
        return self.changes_crontab or self.stop_scan or bool(self.resume_run)


def make_plan(action: str, crontab: Crontab, desired: Dict[str, str], processes: List[Process],
              lock_info=None, version: str = "", app_dir: str = "",
              code_mtime: Optional[float] = None, can_stop: bool = True,
              now: Optional[float] = None, stopped_earlier: Optional[dict] = None) -> Plan:
    if action == "remove":
        desired = {key: "" for key in KEYS}
    changes = [Change(key, crontab.ours(key), desired.get(key, "")) for key in KEYS]
    if action == "show":
        changes = [Change(key, crontab.ours(key), "\n".join(crontab.ours(key))) for key in KEYS]
    plan = Plan(action=action, crontab=crontab, changes=changes, processes=processes,
                scan_lock=lock_info, can_stop=can_stop)
    plan.old_procs = {proc.pid: why for proc in processes
                      if (why := process_is_old(proc, app_dir, code_mtime, now))}
    if lock_info is not None:
        plan.scan_old = lock_is_old(lock_info, version, app_dir)
        plan.scan_from_cron = getattr(lock_info, "triggered_by", "") in CRON_TRIGGERS
        # 걸기: cron 이 띄운 것과 옛 판은 늘 멈추고 새 판으로 다시 띄운다 - 줄이 그대로여도
        # (2026-12-09 "멈추게 하고 재기동까지 한 번에, 선택권 없이"). 보기만은 `--show`.
        wanted = action == "remove" or (action == "install" and (bool(plan.scan_old) or plan.scan_from_cron))
        plan.stop_scan = wanted and can_stop
    elif (action == "install" and can_stop and stopped_earlier
          and stopped_earlier.get("by") == SETUP_CRON_BY):
        # 아무것도 안 도는데 우리가 건 중지 요청이 남아 있다 - 멈춘 뒤 다시 뜨지 못했다.
        plan.resume_run = str(stopped_earlier.get("run_id") or "")
    return plan


# -- 멈추기를 기다리고 다시 띄우기 ----------------------------------------------

FREE, TAKEN, TIMEOUT, INTERRUPTED = "free", "taken", "timeout", "interrupted"


def still_finishing(holder) -> bool:
    """잠금을 놓은 실행의 프로세스가 아직 마무리 중인가 (이 장비에서 cron · 터미널로 뜬 것만 안다)."""

    from . import scan_lock

    return (getattr(holder, "triggered_by", "") in EXITING_TRIGGERS and holder.on_this_host
            and scan_lock._pid_alive(holder.pid))


def wait_for_stop(data_dir: Path, holder, version: str, app_dir: str,
                  tell: Callable[[str], None] = print, timeout: Optional[float] = None,
                  sleep: Optional[Callable[[float], None]] = None,
                  clock: Optional[Callable[[], float]] = None) -> str:
    """안전 중지를 건 스캔(`holder` - `scan_lock.LockInfo`)이 멈추고 마무리까지 끝내기를 기다린다.

    `FREE` 잠금이 비고 프로세스도 끝남 / `TAKEN` 이 판의 다른 실행이 쥠 (사람이 열었거나 새 줄이
    먼저 띄움 - 다시 띄울 것 없음) / `TIMEOUT` / `INTERRUPTED` (Ctrl+C - 기다림만 그만).

    스캔은 잠금을 놓은 **뒤에** 요약 · 헬스체크 · 보고서를 남기며 스캔 DB 에 쓴다 - 잠금만 보고
    준비(`prepare`)를 시작하면 그 쓰기와 부딪쳐 "database is locked" 가 난다 (2026-12-09 실기
    `[SM E-J8MG2-DXHK6-01J2N-OE]`). 그래서 이 장비의 프로세스면 끝날 때까지 기다린다. 기다리는
    사이 **옛 판** 실행이 이어 잠금을 쥐면 (잠금을 기다리던 옛 밤 스캔) 그것에도 안전 중지를 건다."""

    from . import scan_lock

    timeout = STOP_WAIT_SECONDS if timeout is None else timeout
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    started = told = clock()
    said_finishing = False
    try:
        while True:
            info = scan_lock.read_lock(data_dir) if scan_lock.is_locked(data_dir) else None
            if info is None:
                if not still_finishing(holder):
                    return FREE
                if not said_finishing:
                    said_finishing = True
                    tell(f"  {pad('')}잠금을 놓았습니다 - 마무리(요약 · 헬스체크 · 보고서)가 끝나기를 "
                         f"기다립니다 (PID {holder.pid})")
            elif info.run_id != holder.run_id:
                if not lock_is_old(info, version, app_dir):
                    return TAKEN
                scan_lock.request_stop(data_dir, info.run_id, by=SETUP_CRON_BY)
                holder, said_finishing = info, False
                tell(f"  {pad('')}옛 판 스캔이 이어 잠금을 쥐었습니다 (run {info.run_id[:8]}, "
                     f"{info.triggered_by}) - 그것에도 안전 중지를 요청했습니다")
            now = clock()
            if now - started >= timeout:
                return TIMEOUT
            if now - told >= STOP_TELL_SECONDS:
                told = now
                tell(f"  {pad('')}멈추기를 기다리는 중 - {_ago(now - started)}")
            sleep(STOP_POLL_SECONDS)
    except KeyboardInterrupt:
        return INTERRUPTED


def in_night_window(settings, now=None) -> bool:
    """지금이 밤 상세 스캔의 시간창인가 (주말 · 공휴일 이어 붙이기까지 - 스캔이 보는 그대로)."""

    from datetime import datetime

    from . import scan_window

    now = now or datetime.now()
    return scan_window.is_within_window(
        now, int(getattr(settings, "detail_scan_window_start_hour", scan_window.DEFAULT_START_HOUR)),
        int(getattr(settings, "detail_scan_window_end_hour", scan_window.DEFAULT_END_HOUR)),
        scan_window.weekend_through(settings))


def restart_key(desired: Dict[str, str], night: bool, daytime_on: bool) -> str:
    """멈춘 스캔을 무엇으로 다시 띄우나 - 지금 시각에 cron 이 띄웠을 줄. 없으면 빈 글.

    밤 시간창이면 밤 줄, 낮이면 낮 줄 (설정 `daytime_scan` 이 꺼져 있으면 낮 스캔은 곧 물러나므로
    띄우지 않는다). `--collector-only` 로 스캔 줄을 지웠으면 없다."""

    if night:
        return "nightly" if desired.get("nightly") else ""
    return "daytime" if desired.get("daytime") and daytime_on else ""


def launch(command: str, popen=None):
    """cron 처럼 띄운다 - 셸 한 줄, 새 세션 (터미널 · VWP 창을 닫아도 산다), 입출력은 줄의 로그로."""

    popen = popen or subprocess.Popen
    return popen(["/bin/sh", "-c", command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)


STARTED, ENDED, WAITING = "started", "ended", "waiting"


def confirm_start(data_dir: Path, proc, old_run_id: str, version: str,
                  timeout: Optional[float] = None, sleep: Optional[Callable[[float], None]] = None,
                  clock: Optional[Callable[[], float]] = None):
    """다시 띄운 스캔이 잠금을 쥐었나 잠깐 지켜본다 - (`STARTED`, 잠금) / (`ENDED`, 끝 코드) /
    (`WAITING`, None) (아직 잠금을 기다리는 중 - 옛 스캔이 덜 멈췄다)."""

    from . import scan_lock

    timeout = START_CHECK_SECONDS if timeout is None else timeout
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    deadline = clock() + timeout
    while True:
        info = scan_lock.read_lock(data_dir) if scan_lock.is_locked(data_dir) else None
        if info is not None and info.run_id != old_run_id and info.version == version:
            return STARTED, info
        code = proc.poll()
        if code is not None:
            return ENDED, code
        if clock() >= deadline:
            return WAITING, None
        sleep(1.0)


# -- 뒤에서 이어 하기 ---------------------------------------------------------
# 2026-12-13 사용자: "setup_cron.csh 를 돌리면 15분 넘게 기다려 run.csh 실행하는 걸 잊을 정도".
# 앞(터미널)에서는 줄 걸기와 안전 중지 요청만 하고 몇 초 안에 끝낸다. 멈추기 기다림 · 준비 ·
# 다시 띄우기는 새 세션의 프로세스(`smvwp_cli.py cron --finish-from <넘길 것>`)가 이어 하고
# `logs/setup_cron.log` 에 남긴다. `--wait` 면 예전처럼 여기서 끝까지.
BEHIND_LOG = "setup_cron.log"
BEHIND_STATE_PREFIX = "setup_cron_handover_"
BEHIND_MARK = "setup_cron_running.json"
# 표시를 믿는 시간 - 다른 장비의 것이라 PID 를 못 볼 때. 기다림 최대 15분 + 준비 + 다시 띄우기.
BEHIND_STALE_SECONDS = 60 * 60
# 앞서 넘긴 것이 아직 돌면 끝나기를 기다린다 - 둘이 나란히 준비 · 다시 띄우기를 하지 않게.
BEHIND_TURN_WAIT_SECONDS = 30 * 60


def _view(data_dir) -> Path:
    return Path(data_dir) / "view"


def behind_log(data_dir) -> str:
    return f"{data_dir}/logs/{BEHIND_LOG}"


def save_handover(data_dir, holder, stop_scan: bool, resume_run: str, desired: Dict[str, str],
                  python_bin: str, app_dir: str) -> Path:
    """뒤에서 이어 할 것을 파일로 - 멈추기를 기다릴 잠금(`holder`)과 다시 띄울 줄. 넘길 때마다 따로."""

    import json
    from dataclasses import asdict

    folder = _view(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{BEHIND_STATE_PREFIX}{os.getpid()}.json"
    path.write_text(json.dumps({
        "data_dir": str(data_dir), "holder": asdict(holder) if holder is not None else None,
        "stop_scan": bool(stop_scan), "resume_run": resume_run or "", "desired": dict(desired),
        "python_bin": python_bin, "app_dir": app_dir,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def load_handover(path: Path) -> dict:
    import json

    from . import scan_lock

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    holder = raw.get("holder")
    raw["holder"] = scan_lock.LockInfo(**holder) if holder else None
    return raw


def behind_command(python_bin: str, app_dir: str, data_dir: str, state: Path) -> str:
    """뒤에서 이어 할 프로세스의 명령 - `nice` 는 붙이지 않는다 (다시 띄우는 스캔 줄이 붙인다 -
    두 번이면 cron 의 스캔보다 낮아진다)."""

    return (f"{python_bin} {app_dir}/smvwp_cli.py cron --finish-from {state} "
            f"--data-dir {data_dir} >> {behind_log(data_dir)} 2>&1")


def mark_behind(data_dir, pid: int) -> None:
    """뒤에서 이어 하는 중이라는 표시 (`<data>/view/setup_cron_running.json`) - 못 써도 넘어간다."""

    import json
    from datetime import datetime, timezone

    from . import scan_lock

    try:
        folder = _view(data_dir)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / BEHIND_MARK).write_text(json.dumps({
            "host": scan_lock.this_host(), "pid": int(pid),
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "log": behind_log(data_dir)}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def running_behind(data_dir, now=None) -> Optional[dict]:
    """뒤에서 이어 하는 setup_cron 의 표시 (host · pid · started_at · log · seconds), 없거나 끝났으면 None.

    이 장비의 것은 PID 로, 다른 장비의 것은 시각(`BEHIND_STALE_SECONDS`)으로만 본다."""

    import json
    from datetime import datetime, timezone

    from . import scan_lock

    try:
        raw = json.loads((_view(data_dir) / BEHIND_MARK).read_text(encoding="utf-8"))
        began = datetime.fromisoformat(raw["started_at"])
        pid = int(raw["pid"])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    age = ((now or datetime.now(timezone.utc)) - began).total_seconds()
    if age > BEHIND_STALE_SECONDS:
        return None
    if raw.get("host", "") in ("", scan_lock.this_host()) and not scan_lock._pid_alive(pid):
        return None
    raw["pid"], raw["seconds"] = pid, max(0.0, age)
    return raw


def clear_behind(data_dir, pid: int) -> None:
    """우리 표시만 지운다 (뒤이어 넘긴 것이 이미 제 표시를 썼으면 그대로)."""

    import json

    path = _view(data_dir) / BEHIND_MARK
    try:
        if int(json.loads(path.read_text(encoding="utf-8")).get("pid", -1)) == int(pid):
            path.unlink()
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def wait_turn(data_dir, own_pid: int, tell: Callable[[str], None] = print, timeout: Optional[float] = None,
              sleep: Optional[Callable[[float], None]] = None,
              clock: Optional[Callable[[], float]] = None) -> bool:
    """앞서 넘긴 것이 아직 돌면 끝나기를 기다린다 - True 면 차례가 옴, False 면 시간이 다 됨 (그래도 간다)."""

    timeout = BEHIND_TURN_WAIT_SECONDS if timeout is None else timeout
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    started = clock()
    said = False
    while True:
        other = running_behind(data_dir)
        if other is None or other["pid"] == own_pid:
            return True
        if not said:
            said = True
            tell(f"  {pad('')}앞서 돌린 setup_cron 이 아직 이어 하는 중입니다 (PID {other['pid']}) - "
                 f"끝나기를 기다립니다")
        if clock() - started >= timeout:
            return False
        sleep(STOP_POLL_SECONDS)


# -- 보여 주기 ----------------------------------------------------------------

def _strip(line: str) -> str:
    for marker in MARKERS.values():
        line = line.replace(marker, "")
    return line.strip()


def changed_words(old: str, new: str, limit: int = 3) -> List[str]:
    """두 줄에서 달라진 낱말 - `"/old/smvwp_cli.py -> /new/smvwp_cli.py"`. 낱말 수가 다르면 빈 목록."""

    a, b = _strip(old).lstrip("#").split(), _strip(new).split()
    if len(a) != len(b):
        return []
    return [f"{x} -> {y}" for x, y in zip(a, b) if x != y][:limit]


def state_text(lines: List[str]) -> str:
    if not lines:
        return "없음"
    if all(line.lstrip().startswith("#") for line in lines):
        return "꺼 둠"
    return "걸림"


def _ago(seconds) -> str:
    seconds = int(seconds or 0)
    if seconds < 60:
        return f"{seconds}초째"
    if seconds < 3600:
        return f"{seconds // 60}분째"
    return f"{seconds // 3600}시간 {seconds % 3600 // 60}분째"


def pad(name: str) -> str:
    width = sum(2 if ord(ch) > 0x2E80 else 1 for ch in name)
    return name + " " * max(1, NAME_WIDTH - width)


def render(plan: Plan, head: List[str], scan_age=None, scan_started: str = "") -> List[str]:
    """터미널에 보일 줄 - 머리, [1] 지금 crontab, [2] 돌고 있는 것, [3] 바꿀 것, [4] 돌고 있는 것은."""

    out = list(head)
    out.append("")
    out.append("[1] 지금 이 계정의 crontab (이 장비)")
    if not plan.crontab.ok:
        out.append(f"  읽지 못했습니다: {plan.crontab.error}")
    for key in KEYS:
        lines = plan.crontab.ours(key)
        out.append(f"  {pad(NAMES[key])}{state_text(lines)}")
        for line in lines:
            out.append(f"      {_strip(line)}")
    others = len(plan.crontab.others())
    out.append(f"  다른 줄 {others}개 - 건드리지 않습니다" if others else "  다른 줄은 없습니다")

    out.append("")
    out.append("[2] 지금 돌고 있는 것")
    if plan.scan_lock is None and not plan.processes:
        out.append("  돌고 있는 수집 · 상세 스캔이 없습니다 (이 장비 ps, 그리고 상세 스캔 잠금)")
    if plan.scan_lock is not None:
        info = plan.scan_lock
        ver = f"판 {info.version}" if getattr(info, "version", "") else "판 모름"
        old = f" - 옛 판 ({plan.scan_old})" if plan.scan_old else " - 이 판"
        age = f" ({_ago(scan_age)})" if scan_age is not None else ""
        started = scan_started or (info.started_at[:16].replace("T", " ") + " UTC")
        out.append(f"  {pad('상세 스캔')}{info.host or '?'} · PID {info.pid} · {info.triggered_by} · "
                   f"{started} 시작{age} · {ver}{old}")
    for proc in plan.processes:
        if plan.scan_lock is not None and proc.what == "scan" and proc.pid == plan.scan_lock.pid:
            continue
        name = "수집" if proc.what == "collect" else "상세 스캔(대기·낮)"
        why = plan.old_procs.get(proc.pid, "")
        out.append(f"  {pad(name)}이 장비 · PID {proc.pid} · {proc.user} · {_ago(proc.seconds)}"
                   + (f" - 옛 코드 ({why})" if why else ""))
    out.append("  (다른 장비의 수집은 여기서 보이지 않습니다. 상세 스캔은 잠금으로 어느 장비든 보입니다)")

    if plan.action == "show":
        return out

    out.append("")
    out.append("[3] 바꿀 것")
    for change in plan.changes:
        kind = change.kind
        out.append(f"  {pad(NAMES[change.key])}{KIND_TEXT[kind]}")
        if kind == CHANGE:
            for line in change.old:
                out.append(f"      지금: {_strip(line)}")
            out.append(f"      새로: {_strip(change.new)}")
            if len(change.old) == 1:
                if change.old[0].lstrip().startswith("#"):
                    out.append("      바뀌는 곳: 꺼 둔 줄(#)을 다시 켭니다")
                for words in changed_words(change.old[0], change.new):
                    out.append(f"      바뀌는 곳: {words}")
        elif kind == ADD:
            out.append(f"      새로: {_strip(change.new)}")
        elif kind == REMOVE:
            for line in change.old:
                out.append(f"      지움: {_strip(line)}")

    out.append("")
    out.append("[4] 돌고 있는 것은")
    if plan.scan_lock is None and not plan.processes:
        out.append("  돌고 있는 것 없음")
    if plan.resume_run:
        out.append(f"  {pad('상세 스캔')}지난 setup_cron 이 멈춘 스캔(run {plan.resume_run[:8]})이 다시 뜨지 "
                   "않았습니다")
        out.append(f"  {pad('')}-> 준비 뒤 새 판으로 다시 띄웁니다 (지금 시각의 줄)")
    if plan.scan_lock is not None:
        if plan.stop_scan:
            out.append(f"  {pad('상세 스캔')}안전 중지 요청 -> 걷던 폴더를 몇 초 안에 접고 스스로 멈춥니다")
            out.append(f"  {pad('')}(kill 하지 않음). 잰 것은 남고, 남은 하위 폴더는 다시 띄운 스캔이 잇습니다")
            if plan.action == "install":
                out.append(f"  {pad('')}멈출 때까지 여기서 기다렸다가(최대 {STOP_WAIT_SECONDS // 60}분) "
                           "새 판으로 다시 띄웁니다")
                out.append(f"  {pad('')}- 지금 시각의 줄 (밤이면 밤 상세 스캔, 낮이면 낮 상세 스캔). "
                           "남은 계정부터 이어 잽니다")
                why = f"옛 판 ({plan.scan_old})" if plan.scan_old else "cron 이 띄운 것 - 새 줄로 갈아 얹습니다"
                out.append(f"  {pad('')}까닭: {why}")
            else:
                out.append(f"  {pad('')}남은 계정은 다음 실행이 이어서 잽니다")
        elif not plan.can_stop:
            out.append(f"  {pad('상세 스캔')}그대로 - 멈추는 것은 관리자만 합니다")
        else:
            out.append(f"  {pad('상세 스캔')}그대로 둡니다 - 사람이 창 · 터미널에서 연 이 판의 스캔")
    if any(proc.what == "collect" for proc in plan.processes):
        out.append(f"  {pad('수집')}그대로 둡니다 - 보통 1분 안에 끝나고, 다음 15분부터 새 줄로 돕니다")
    waiting = [proc for proc in plan.processes if proc.what == "scan"
               and (plan.scan_lock is None or proc.pid != plan.scan_lock.pid)]
    if waiting:
        out.append(f"  {pad('대기·낮 스캔')}그대로 둡니다 - 잠금이 비면 돌거나 스스로 끝납니다"
                   + (" (옛 판이 잠금을 쥐면 그것도 멈춥니다)" if plan.stop_scan else ""))
    if plan.action == "install" and plan.can_stop:
        out.append(f"  {pad('준비')}새 판에 DB 를 맞추고 창이 읽을 요약을 남깁니다 (prepare - 상세 스캔이 "
                   "멈춘 뒤)")
    return out
