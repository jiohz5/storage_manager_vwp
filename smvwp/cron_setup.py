"""cron 걸기 · 내리기 · 보기 - 지금 상태, 돌고 있는 것, 바꿀 것을 보여 주고 바로 바꾼다.

`setup_cron.csh` 가 부른다 (`smvwp_cli.py cron`). 예전에는 csh 가 줄을 만들어 말없이 갈아
끼웠다 - 무엇이 걸려 있었고, 지금 무엇이 돌고 있고, 무엇이 무엇으로 바뀌는지 알 수 없었다
(2026-12-08 사용자 요청). 이제 넷을 차례로 보인다:

1. 지금 이 계정의 crontab 에 걸린 우리 줄 셋 (다른 줄은 세기만 하고 건드리지 않는다)
2. 지금 돌고 있는 수집 · 상세 스캔 - 상세 스캔은 잠금 파일로(어느 장비든), 나머지는 이 장비의
   `ps` 로. 옛 판인지도 (잠금의 판, 프로세스가 뜬 때와 지금 파일의 시각, 앱 폴더)
3. 줄마다 그대로 / 바꿈(지금 -> 새로) / 새로 등록 / 지움
4. 돌고 있는 것을 어떻게 하나 - 옛 판으로 도는 상세 스캔, 그리고 줄을 바꿀 때 cron 이 띄워
   돌고 있던 상세 스캔은 **안전 중지 요청** (kill 하지 않는다 - `scan_lock`). 사람이 창 ·
   터미널에서 연 이 판의 스캔과 곧 끝나는 수집은 그대로

묻지 않는다 (2026-12-09 사용자 요청 - "걸려 있던 job 들은 안전 중지를 요청하면서 새 cron 을
얹게, yes/no 고를 필요도 없이"). 걸기는 관리자만이라 그 사람이 돌린 것이 곧 뜻이다.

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
        lead = "" if key == "collector" else prefix
        lines[key] = (f"{SCHEDULES[key]} {lead}{python_bin} {app_dir}/smvwp_cli.py {COMMANDS[key]} "
                      f"--data-dir {data_dir} >> {data_dir}/logs/{LOGS[key]} 2>&1 {MARKERS[key]}")
    return lines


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
    can_stop: bool = True             # 관리자가 아니면 못 한다
    keep_running: bool = False
    old_procs: Dict[int, str] = field(default_factory=dict)

    @property
    def changes_crontab(self) -> bool:
        return any(change.kind in (CHANGE, ADD, REMOVE) for change in self.changes)

    @property
    def has_work(self) -> bool:
        return self.changes_crontab or self.stop_scan


def make_plan(action: str, crontab: Crontab, desired: Dict[str, str], processes: List[Process],
              lock_info=None, version: str = "", app_dir: str = "",
              code_mtime: Optional[float] = None, keep_running: bool = False,
              can_stop: bool = True, now: Optional[float] = None) -> Plan:
    if action == "remove":
        desired = {key: "" for key in KEYS}
    changes = [Change(key, crontab.ours(key), desired.get(key, "")) for key in KEYS]
    if action == "show":
        changes = [Change(key, crontab.ours(key), "\n".join(crontab.ours(key))) for key in KEYS]
    plan = Plan(action=action, crontab=crontab, changes=changes, processes=processes,
                scan_lock=lock_info, keep_running=keep_running, can_stop=can_stop)
    plan.old_procs = {proc.pid: why for proc in processes
                      if (why := process_is_old(proc, app_dir, code_mtime, now))}
    if lock_info is not None:
        plan.scan_old = lock_is_old(lock_info, version, app_dir)
        plan.scan_from_cron = getattr(lock_info, "triggered_by", "") in CRON_TRIGGERS
        # 걸기: 옛 판이면, 그리고 줄을 바꾸는데 cron 이 띄운 것이면 - 새 줄이 이어서 잰다. 줄이
        # 그대로면 cron 스캔도 그대로 (보러 왔다가 밤 스캔을 멈추게 하지 않게).
        replaced = plan.scan_from_cron and plan.changes_crontab
        wanted = action == "remove" or (action == "install" and (bool(plan.scan_old) or replaced))
        plan.stop_scan = wanted and not keep_running and can_stop
    return plan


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
        out.append("  할 것 없음")
    if plan.scan_lock is not None:
        if plan.stop_scan:
            out.append(f"  {pad('상세 스캔')}안전 중지 요청 -> 재던 디렉터리를 마저 끝내고 스스로 멈춥니다")
            out.append(f"  {pad('')}(kill 하지 않음 - 몇 분 걸릴 수 있음). 잰 것은 남고, 남은 계정은")
            out.append(f"  {pad('')}다음 실행이 이어서 잽니다"
                       + (" (새 판의 밤 줄 22:00 또는 낮 줄)" if plan.action == "install" else ""))
            if plan.action == "install" and not plan.scan_old:
                out.append(f"  {pad('')}까닭: cron 이 띄운 것 - 새 줄로 갈아 얹습니다")
        elif not plan.can_stop:
            out.append(f"  {pad('상세 스캔')}그대로 - 멈추는 것은 관리자만 합니다")
        elif plan.keep_running:
            out.append(f"  {pad('상세 스캔')}그대로 둡니다 (--keep-running)")
        elif plan.scan_from_cron:
            out.append(f"  {pad('상세 스캔')}그대로 둡니다 - 이 판, 그리고 cron 줄이 그대로입니다")
        else:
            out.append(f"  {pad('상세 스캔')}그대로 둡니다 - 사람이 창 · 터미널에서 연 이 판의 스캔")
    if any(proc.what == "collect" for proc in plan.processes):
        out.append(f"  {pad('수집')}그대로 둡니다 - 보통 1분 안에 끝나고, 다음 15분부터 새 줄로 돕니다")
    waiting = [proc for proc in plan.processes if proc.what == "scan"
               and (plan.scan_lock is None or proc.pid != plan.scan_lock.pid)]
    if waiting:
        out.append(f"  {pad('대기·낮 스캔')}그대로 둡니다 - 잠금이 비면 돌거나 스스로 끝납니다")
    return out
