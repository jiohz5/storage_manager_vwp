"""경로 표(큰 파일·용량 변화)에서 바로 손댈 수 있게 - 터미널, 주인, 목록 넘기기.

## 왜

표에서 큰 파일이나 크게 는 폴더를 찾아도 그다음이 막혔다.

- 그 자리로 가려면 경로를 손으로 옮겨 적어 터미널에서 `cd` 해야 했다.
- 공용 프로젝트 계정이라 **누구 것인지**를 알아야 그 사람에게 말할 수 있는데,
  표에는 주인이 없었다.
- 남에게 "이것 좀 보고 지워 달라" 고 하려면 목록을 넘겨야 하는데, 복사도 저장도
  안 됐다.

경로 목록이 있는 표에는 늘 **목록 보기** 단추가 있다 - 표 전체를 글로 펼친 창
(`ListViewer`)이 떠서 마우스로 골라 긁거나 모두 복사하고, 필요하면 거기서 파일로
저장한다. 바로 복사하던 단추는 무엇이 복사됐는지 보이지 않았다.

## 지키는 것

- **이 도구는 지우지 않는다.** 터미널을 그 폴더에서 열어 줄 뿐이고, 무엇을 할지는
  사람이 정한다.
- 주인은 화면을 그릴 때 `stat` 해서 본다 (스캔 DB 에는 큰 파일의 주인이 없다).
  NFS 가 답하지 않아도 창이 멈추지 않게 작업 스레드에서 하고, 결과가 오는 대로
  칸을 채운다. 한 번 본 경로는 기억한다.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import shutil
import subprocess
import tempfile
import time
import types
import weakref
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Set

from ..qt import sip
from ..qt.QtCore import QPoint, Qt, QTimer, pyqtSignal
from ..qt.QtGui import QColor, QFontDatabase
from ..qt.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
)

from .. import i18n, raw_names
from ..scheduler import ThreadWorker, emit_safely
from . import dialogs, icons, theme, widgets

logger = logging.getLogger(__name__)

# 경로 칸에 넣어 두는 **전체** 경로. 화면 글은 계정 기준으로 줄인 것이라 그것으로는
# 그 자리로 갈 수 없다.
FULL_PATH_ROLE = Qt.UserRole + 40
# 큰 파일 표는 파일이다 - 터미널은 그 파일이 든 폴더에서 연다.
IS_FILE_ROLE = Qt.UserRole + 41
# 지금 없는 경로의 줄이라 취소선을 그었다 (`mark_gone_row`).
GONE_ROLE = Qt.UserRole + 42
# 주인이 몰려 오는 동안 기다렸다가 한 번에 채운다 (ms) - `PathTable._fill_owner`.
OWNER_FLUSH_MS = 250

# 이 순서로 찾는다. 실기(RHEL, MATE)는 mate-terminal 이다.
TERMINALS = (
    ("mate-terminal", "--working-directory={folder}"),
    ("gnome-terminal", "--working-directory={folder}"),
    ("xfce4-terminal", "--working-directory={folder}"),
    ("konsole", "--workdir={folder}"),
)


def terminal_command(folder: str) -> Optional[List[str]]:
    """그 폴더에서 여는 터미널 명령. 깔린 것이 없으면 None."""

    for name, option in TERMINALS:
        program = shutil.which(name)
        if program:
            command = [program, option.format(folder=folder)]
            if name == "mate-terminal":
                # 이미 떠 있는 터미널(공장)이 창을 대신 만들면 그 프로세스의 그룹을 쓴다 -
                # newgrp 로 연 것이 그룹을 못 받는다. 새 프로세스로 띄운다.
                command.append("--disable-factory")
            return command
    return None


def path_group(path: str) -> Optional[str]:
    """그 경로의 과제 그룹 - `/user/abc/path` 면 `abc` (맨 위 폴더 바로 아래 이름).

    내가 든 그룹일 때만 준다. 안 든 그룹에 newgrp 하면 그룹 암호를 묻다가 멈춘다.
    이미 지금 그룹(기본 그룹)이면 바꿀 것이 없어 None."""

    parts = [part for part in path.replace("\\", "/").split("/") if part]
    if len(parts) < 2:
        return None
    name = parts[1]
    try:
        import grp

        gid = grp.getgrnam(name).gr_gid
    except (ImportError, KeyError):
        return None
    if gid == os.getgid():
        return None
    try:
        mine = set(os.getgroups())
    except OSError:
        return None
    return name if gid in mine else None


def group_terminal(command: List[str], group: Optional[str]):
    """그 그룹으로 띄우는 `(명령, 표준 입력에 줄 글)`. 그룹이 없거나 newgrp 가 없으면 그대로.

    `sg 그룹 -c 명령` 은 newgrp 와 같은 것이다 (RHEL 에서 sg 는 newgrp 의 다른 이름) -
    있으면 그것을, 없으면 newgrp 에 명령을 표준 입력으로 준다 (newgrp 가 띄운 셸이 읽는다)."""

    import shlex

    if not group:
        return command, None
    line = shlex.join(command)
    sg = shutil.which("sg")
    if sg:
        return [sg, group, "-c", line], None
    newgrp = shutil.which("newgrp")
    if newgrp:
        return [newgrp, group], line + "\n"
    return command, None


def folder_for(path: str, is_file: bool) -> str:
    return os.path.dirname(path) if is_file else path


# 띄운 터미널이 뜨자마자 꺼지나 지켜보는 동안 (ms) - 그 안에 0 이 아닌 코드로 끝나면 다음 방법으로.
TERMINAL_WATCH_MS = 3000
TERMINAL_POLL_MS = 200
# 이 앱을 띄운 쪽(다른 파이썬 프로그램, conda 등)에서 물려받아 GTK 터미널(mate-terminal)을 뜨자마자
# 끄게 할 수 있는 환경 변수 - 남의 라이브러리를 먼저 읽게 하거나(LD_*), 설정 스키마를 못 찾게 한다.
# 터미널이 바로 꺼지면 이것들을 빼고 한 번 더 연다.
TERMINAL_SUSPECT_ENV = (
    "LD_LIBRARY_PATH", "LD_PRELOAD", "GSETTINGS_SCHEMA_DIR", "GIO_MODULE_DIR", "GIO_EXTRA_MODULES",
    "GTK_PATH", "GTK_EXE_PREFIX", "GTK_DATA_PREFIX", "GTK_IM_MODULE_FILE", "GTK_MODULES",
    "GDK_PIXBUF_MODULE_FILE", "GDK_PIXBUF_MODULEDIR", "FONTCONFIG_FILE", "FONTCONFIG_PATH",
)
# XDG_DATA_DIRS 에 이것이 빠지면 GTK 가 시스템의 설정 스키마를 못 찾는다.
SYSTEM_DATA_DIRS = ("/usr/local/share", "/usr/share")
# 오류 출력에서 까닭으로 보여 줄 줄 - 이 말이 든 마지막 줄 (없으면 마지막 줄).
_REASON_WORDS = ("error", "not installed", "cannot", "can't", "failed", "unable", "undefined symbol",
                 "password", "암호")
REASON_CHARS = 200


def own_lib_dirs() -> List[str]:
    """run.csh 가 LD_LIBRARY_PATH 앞에 넣는 폴더 - 화면 라이브러리의 .so 자리 (터미널에는 필요 없다)."""

    dirs = [str(Path(__file__).resolve().parents[2] / "lib")]
    home = os.environ.get("HOME")
    if home:
        dirs.append(os.path.join(home, ".storage_manager_vwp", "lib"))
    return dirs


def terminal_env(environ: Mapping[str, str], own_dirs: Iterable[str]) -> Dict[str, str]:
    """터미널에 줄 환경 - 이 앱이 넣은 것(run.csh 의 .so 폴더)만 뺀다. 나머지는 사람 것이라 그대로."""

    env = dict(environ)
    mine = {os.path.realpath(folder) for folder in own_dirs}
    parts = [part for part in env.get("LD_LIBRARY_PATH", "").split(":") if part]
    kept = [part for part in parts if os.path.realpath(part) not in mine]
    if kept != parts:
        if kept:
            env["LD_LIBRARY_PATH"] = ":".join(kept)
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def env_suspects(environ: Mapping[str, str]) -> List[str]:
    """터미널을 막았을 수 있는, 물려받은 환경 변수 이름들."""

    names = [name for name in TERMINAL_SUSPECT_ENV if environ.get(name)]
    data = environ.get("XDG_DATA_DIRS")
    if data and "/usr/share" not in data.split(":"):
        names.append("XDG_DATA_DIRS")
    return names


def scrubbed_env(environ: Mapping[str, str]) -> Dict[str, str]:
    """`env_suspects` 를 뺀 환경 - XDG_DATA_DIRS 는 지우지 않고 빠진 시스템 자리만 더한다."""

    env = {name: value for name, value in environ.items() if name not in TERMINAL_SUSPECT_ENV}
    if env.get("XDG_DATA_DIRS"):
        parts = [part for part in env["XDG_DATA_DIRS"].split(":") if part]
        env["XDG_DATA_DIRS"] = ":".join(parts + [d for d in SYSTEM_DATA_DIRS if d not in parts])
    return env


def terminal_attempts(command: List[str], group: Optional[str],
                      environ: Mapping[str, str]) -> List[tuple]:
    """띄워 볼 차례 `[(명령, 표준 입력 글, 환경, 이름)]`.

    그 과제 그룹으로(sg) 먼저, 안 되면 그냥. 물려받은 수상한 환경 변수가 있으면 그것을 뺀 것도
    뒤에 둔다 - 그룹을 지키는 쪽부터 (sg + 뺀 환경이 그냥 + 그대로 환경보다 먼저)."""

    env = terminal_env(environ, own_lib_dirs())
    launch, script = group_terminal(command, group)
    ways = []
    if launch != command:
        ways.append((launch, script, f"{os.path.basename(launch[0])} {group}"))
    ways.append((command, None, os.path.basename(command[0])))
    envs = [(env, "")]
    if env_suspects(env):
        envs.append((scrubbed_env(env), " · " + i18n.t("paths.terminal.clean_env")))
    order = []
    for argv, stdin, name in ways:
        for this_env, note in envs:
            order.append((argv, stdin, this_env, name + note))
    return order


class TerminalLaunch:
    """터미널 띄우기 - 뜨자마자 꺼지면 다음 방법으로, 다 안 되면 까닭을 보여 준다.

    다른 파이썬 프로그램에서 run.csh 를 불러 띄우면 그 프로그램의 환경 변수를 물려받는다.
    mate-terminal 은 GTK 라 그것(LD_LIBRARY_PATH, GSETTINGS_SCHEMA_DIR 등) 때문에 뜨자마자 꺼질 수
    있는데, 예전에는 Popen 만 되면 성공으로 보고 오류 출력은 버려서 아무 말 없이 안 떴다
    (2026-12-17 실기 - '다른 py 에서 run.csh 를 걸어 두고 띄우면 우클릭 터미널 열기가 안 뜬다').

    떠 있는 동안은 `TERMINAL_POLL_MS` 마다 `check` 가 보고, `TERMINAL_WATCH_MS` 넘게 떠 있거나
    0 으로 끝나면(gnome-terminal 처럼 서버에 맡기고 바로 끝나는 것) 된 것으로 본다."""

    def __init__(self, attempts: List[tuple], folder: str, parent=None, suspects=()):
        self.attempts = list(attempts)
        self.folder = folder
        self.parent = parent
        self.suspects = list(suspects)
        self.process = None
        self.errors = None   # 지금 차례의 오류 출력 (임시 파일)
        self.current: Optional[tuple] = None
        self.failures: List[tuple] = []   # [(이름, 끝 코드 또는 None, 까닭)]
        self.started_at = 0.0
        self.done = False
        self.opened = False

    def start(self) -> bool:
        """다음 차례로 띄운다. 띄운 것이 있으면 True - 뜬 채로 남는지는 `check` 가 본다."""

        while self.attempts:
            argv, script, env, name = self.attempts.pop(0)
            errors = tempfile.TemporaryFile()
            try:
                process = subprocess.Popen(
                    argv, stdin=subprocess.PIPE if script else subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True, env=env,
                )
                if script:
                    process.stdin.write(os.fsencode(script))
                    process.stdin.close()
            except OSError as exc:
                errors.close()
                logger.exception("터미널을 열지 못했습니다: %s", argv[0])
                self.failures.append((name, None, str(exc)))
                continue
            self.process, self.errors, self.current = process, errors, (argv, script, env, name)
            self.started_at = time.monotonic()
            QTimer.singleShot(TERMINAL_POLL_MS, self.check)
            return True
        return False

    def check(self) -> None:
        if self.done or self.process is None:
            return
        try:
            code = self.process.poll()
        except Exception:   # 못 보면 떠 있는 것으로 (시험의 가짜 프로세스도)
            code = None
        if not isinstance(code, int):
            if time.monotonic() - self.started_at < TERMINAL_WATCH_MS / 1000:
                QTimer.singleShot(TERMINAL_POLL_MS, self.check)
            else:
                self._opened()
            return
        if code == 0:
            self._opened()
            return
        name = self.current[3]
        reason = self._reason()
        self.failures.append((name, code, reason))
        logger.warning("터미널이 뜨자마자 꺼졌습니다 - %s, 끝 코드 %d: %s", name, code, reason or "-")
        self._close_errors()
        if not self.start():
            self.give_up()

    def _opened(self) -> None:
        self.done = self.opened = True
        self._close_errors()
        if self.failures:
            logger.warning("터미널은 %s 로 열었습니다 (앞의 %d가지는 바로 꺼짐)",
                           self.current[3], len(self.failures))

    def _reason(self) -> str:
        """오류 출력에서 까닭 한 줄."""

        try:
            self.errors.seek(0, os.SEEK_END)
            size = self.errors.tell()
            self.errors.seek(max(0, size - 8192))
            text = self.errors.read().decode("utf-8", "replace")
        except (OSError, ValueError, AttributeError):
            return ""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            return ""
        picked = [line for line in lines if any(word in line.lower() for word in _REASON_WORDS)]
        return (picked or lines)[-1][:REASON_CHARS]

    def _close_errors(self) -> None:
        if self.errors is not None:
            try:
                self.errors.close()
            except OSError:
                pass
            self.errors = None

    def give_up(self) -> None:
        """어느 차례로도 안 떴다 - 폴더 경로를 복사해 두고 까닭을 보여 준다."""

        self.done = True
        self._close_errors()
        tries = "\n".join(
            i18n.t("paths.terminal.try", how=name, code="-" if code is None else code,
                   reason=reason or i18n.t("paths.terminal.no_output"))
            for name, code, reason in self.failures)
        logger.error("터미널을 열지 못했습니다 - %s · 의심 환경 %s",
                     " / ".join(f"{name} {code}: {reason}" for name, code, reason in self.failures),
                     ",".join(self.suspects) or "-")
        suspects = (i18n.t("paths.terminal.suspects", names=", ".join(self.suspects))
                    if self.suspects else "")
        QApplication.clipboard().setText(self.folder)
        parent = self.parent
        if parent is not None and sip.isdeleted(parent):
            parent = None
        QMessageBox.information(
            parent, i18n.t("paths.terminal.title"),
            i18n.t("paths.terminal.died", tries=tries, suspects=suspects, path=self.folder))


def open_terminal(path: str, is_file: bool, parent=None) -> Optional[TerminalLaunch]:
    """`path` 자리에서 터미널을 연다. 못 열면 경로를 복사해 두고 그렇다고 말한다.

    터미널은 이 창과 따로 산다 (새 세션) - 창을 닫아도 터미널은 남는다. 띄웠으면 지켜보는
    `TerminalLaunch` 를, 깔린 터미널이 없거나 하나도 못 띄웠으면 None."""

    from .. import usage_log

    usage_log.note(usage_log.TERMINAL_OPENED)
    folder = folder_for(path, is_file)
    command = terminal_command(raw_names.real(folder))      # 터미널은 진짜 이름으로 (`raw_names`)
    if command is not None:
        # 그 과제 그룹으로 (newgrp) - 거기서 만든 파일이 과제 그룹을 받게. 안 되면 그냥 연다.
        attempts = terminal_attempts(command, path_group(path), os.environ)
        launch = TerminalLaunch(attempts, folder, parent, env_suspects(attempts[0][2]))
        if launch.start():
            return launch
        launch.give_up()
        return None
    QApplication.clipboard().setText(folder)
    QMessageBox.information(
        parent, i18n.t("paths.terminal.title"), i18n.t("paths.terminal.none", path=folder)
    )
    return None


# -- 주인 ---------------------------------------------------------------------

def stat_owner(path: str) -> str:
    """그 경로의 주인 이름. 없어졌으면 '없음', 못 읽으면 '?'."""

    return stat_facts(path)[0]


def stat_facts(path: str):
    """`(주인 이름, 수정 시각 epoch)` - stat 한 번으로. 못 보면 시각은 None.

    수정 시각은 '오래 안 건드림' 을 가리는 데 쓴다 - 무엇부터 정리할지 고르기 쉽게.
    폴더는 그 폴더의 항목이 마지막으로 바뀐 때다 (바로 든 파일을 넣거나 뺀 때)."""

    from ..detail_scan import owner_name

    try:
        info = os.lstat(raw_names.real(path))
    except FileNotFoundError:
        return i18n.t("paths.owner.gone"), None
    except OSError:
        return "?", None
    return owner_name(info.st_uid), info.st_mtime


class OwnerLookup(ThreadWorker):
    """경로들의 주인을 작업 스레드에서 본다. 하나 알 때마다 `found(경로, 이름)`.

    신호는 GUI 스레드로 건너가 칸을 채운다. 도는 중에 표가 다시 그려지면 마지막
    요청 하나를 기억했다가 한 번 더 돈다 (`COALESCE`)."""

    THREAD_NAME = "smvwp-owner"
    COALESCE = True
    found = pyqtSignal(str, str)
    _known: Dict[str, str] = {}
    # 같은 stat 의 수정 시각 (`stat_facts`). 주인과 함께 남는다.
    _mtimes: Dict[str, Optional[float]] = {}

    def known(self, path: str) -> Optional[str]:
        return self._known.get(path)

    def mtime(self, path: str) -> Optional[float]:
        return self._mtimes.get(path)

    def facts(self, paths: Iterable[str]) -> Dict[str, tuple]:
        """아는 것만 `{경로: (주인, 수정 시각)}`."""

        return {path: (self._known[path], self._mtimes.get(path))
                for path in paths if path in self._known}

    def request(self, paths: Iterable[str]) -> bool:
        wanted = [path for path in dict.fromkeys(paths) if path not in self._known]
        return bool(wanted) and self.start(wanted)

    def _work(self, paths: List[str]):
        from .. import path_check

        gone, present = [], []
        for path in paths:
            if path not in self._known:
                try:
                    owner, mtime = stat_facts(path)
                except Exception:   # 주인 하나 못 봐도 나머지는 본다
                    owner, mtime = "?", None
                self._mtimes[path] = mtime
                self._known[path] = owner
                # 없어진 것은 새로고침의 확인과 같이 기억한다 - 그래야 표가 그 줄을 '없어짐' 으로 맨
                # 아래에 두고 합계에서 뺀다. 예전에는 주인 칸만 '없음', 마지막 수정 '-' 로 다른 줄과
                # 섞여 남았다 (2026-12-18 사용자 "지금 기준으로 삭제되거나 정리되면 취소선을 긋든가 해서
                # 유효하지 않은 데이터로 구분").
                if owner == i18n.t("paths.owner.gone"):
                    gone.append(path)
                elif owner != "?":
                    present.append(path)
            emit_safely(self, "found", path, self._known[path])
        if gone or present:
            path_check.record(gone=gone, present=present)
        return len(paths)


class PathRecheck(ThreadWorker):
    """새로고침 때 목록의 경로들이 아직 있나 다시 본다 (`path_check.recheck`, lstat 만).

    본 김에 주인·수정 시각 기억(`OwnerLookup`)도 고친다 - 없어진 것은 주인 칸이 '없음',
    다시 생긴 것은 지금 주인. 끝나면 `finished(path_check.Result)`."""

    THREAD_NAME = "smvwp-recheck"
    COALESCE = True

    def _work(self, paths: List[str]):
        from .. import path_check
        from ..detail_scan import owner_name

        result = path_check.recheck(paths)
        gone = i18n.t("paths.owner.gone")
        for path, seen in result.looks.items():
            if seen.state == path_check.GONE:
                OwnerLookup._mtimes[path] = None
                OwnerLookup._known[path] = gone
            elif seen.state == path_check.PRESENT:
                try:
                    owner = owner_name(seen.uid)
                except Exception:   # 주인 이름 하나 못 봐도 나머지는 본다
                    owner = "?"
                OwnerLookup._mtimes[path] = seen.mtime
                OwnerLookup._known[path] = owner
        return result


def mark_gone_row(table, row: int, gone: bool) -> None:
    """지금 없는 경로의 줄 - 칸마다 취소선과 흐린 글자 (칸에 붙어 정렬해도 줄을 따라간다), 경로가 든 칸의
    툴팁에 언제 없다고 봤나. 그 줄의 크기 · 날짜는 없어지기 전에 스캔이 잰 값이라 유효하지 않다."""

    from .. import path_check

    for column in range(table.columnCount()):
        item = table.item(row, column)
        if item is None or bool(item.data(GONE_ROLE)) == gone:
            continue
        font = item.font()
        font.setStrikeOut(gone)
        item.setFont(font)
        item.setData(Qt.ForegroundRole, QColor(theme.TEXT_FAINT) if gone else None)
        item.setData(GONE_ROLE, True if gone else None)
        path = item.data(FULL_PATH_ROLE)
        if not path:
            continue
        tip = item.toolTip().split("\n\n" + GONE_TIP_MARK)[0].split(GONE_TIP_MARK)[0]
        if gone:
            when = path_check.gone_at(path)
            tip = (tip + "\n\n" if tip else "") + GONE_TIP_MARK + i18n.t(
                "paths.gone_tip", time=datetime.fromtimestamp(when).strftime("%m-%d %H:%M") if when else "-")
        item.setToolTip(tip)


# 경로 칸 툴팁에서 '지금 없음' 덧붙임을 가르는 표 (다시 그을 때 겹치지 않게)
GONE_TIP_MARK = "✕ "


class PathTable:
    @property
    def on_owner(self) -> Optional[Callable[[str], None]]:
        """주인 이름을 받을 것 - 없거나 받던 쪽이 사라졌으면 None."""

        held = self._on_owner
        if isinstance(held, weakref.WeakMethod):
            return held()
        return held

    @on_owner.setter
    def on_owner(self, call: Optional[Callable[[str], None]]) -> None:
        # 객체의 메서드(상세 스캔 탭의 `_open_person`)는 약하게 쥔다. 이 표의 신호 연결과 줄 끝 단추는
        # Qt(C++)가 쥐어 파이썬 gc 가 못 보는 고리가 된다 - 강하게 쥐면 탭을 놓아도 풀리지 않는다
        # (PySide6 CI 2026-12-21 `test_a_dropped_tab_is_freed_while_crontab_is_still_being_read`).
        self._on_owner = weakref.WeakMethod(call) if isinstance(call, types.MethodType) else call


    """경로 표 하나에 터미널·주인·목록 넘기기를 붙인다.

    - 두 번 누르면 그 자리에서 터미널 (파일이면 그 파일이 든 폴더). 주인 칸을 두 번 누르면 사람별의
      그 사람 (`on_owner` 를 단 표만).
    - 오른쪽 버튼: 터미널 열기 / 경로 복사. 같은 것이 마우스가 올라간 줄 끝에 작은 단추로도 선다
      (`RowActions`, 2026-12-21 - 우클릭 · 두 번 누르기를 모르는 사람에게도 보이게).
    - 주인 칸은 사람마다 늘 같은 색의 알약 (`widgets.CellDelegate.OWNER_ROLE`).
    - `owner_column` 칸은 주인이 오는 대로 채운다. 그 칸 머리를 누르면 주인 고르기 (`OwnerPicker`).
    - `bar()` 가 돌려주는 줄: 경로 · 주인 찾기 칸, 목록 복사·파일로 저장 단추.
    - 찾기 · 주인 고르기는 줄을 숨기기만 한다 (`apply_filter`) - 목록 넘기기 · 주인별 부탁은 보이는
      줄만. 숨긴 줄은 정렬해도 제 내용을 따라간다 (Qt 머리의 숨김은 줄 내용에 붙는다).

    2026-12-16 사용자 "큰 파일 · 큰 폴더 · run 폴더별에서 칸마다 오름 · 내림차순, 특히 주인 칸은 눌러서
    골라 보이게, 옆 메뉴 전반에 거르기 · 찾기 요소를 강화"."""

    def __init__(self, table, path_column: int, owner_column: Optional[int],
                 title: Callable[[], str], file_stem: Callable[[], str],
                 size_column: Optional[int] = None, age_column: Optional[int] = None):
        self.table = table
        self.path_column = path_column
        # 주인 칸. None 이면 주인을 찾지 않는다 (이미 한 사람 것만 모은 표).
        self.owner_column = owner_column
        # '마지막 수정' 칸 - 주인과 같은 stat 에서 온다.
        self.age_column = age_column
        # 크기 칸 (`widgets.NumericItem`, 값은 KB) - 있으면 '주인별 정리 부탁' 단추가 선다.
        self.size_column = size_column
        self._title = title
        self._file_stem = file_stem
        self.owners = OwnerLookup(table)
        self.owners.found.connect(self._fill_owner)
        self.viewer: Optional["ListViewer"] = None
        # 온 주인을 모아 한 번에 채운다 (`_fill_owner`).
        self._owner_pending: Dict[str, str] = {}
        self._owner_timer = None
        # 오른쪽 버튼 메뉴 맨 위에 더할 것 `(이름 글, 부를 것(줄), 보일까(줄)[, 아이콘 이름])` - 표마다.
        # 줄 끝 단추(`RowActions`)에도 같은 것이 아이콘으로 선다 (아이콘이 없으면 `chev`).
        self.menu_actions: list = []
        # 주인 이름을 고르면 (주인 칸 두 번 누르기 · 메뉴 · 줄 끝 단추) - 상세 스캔이 사람별로 옮긴다.
        self._on_owner = None
        table.cellDoubleClicked.connect(self._on_double_click)
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(self._on_menu)
        table.setToolTip(i18n.t("paths.table_tip"))
        # 거르기 - 찾기 글과 고른 주인 (None 이면 모두). `bar()` 가 칸을 단다.
        self.filter_text = ""
        self.owner_pick: Optional[Set[str]] = None
        self.filter_edit: Optional[QLineEdit] = None
        self.owner_btn: Optional[QPushButton] = None
        self.picker: Optional["OwnerPicker"] = None
        self._filter_timer = QTimer(table)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(FILTER_DELAY_MS)
        self._filter_timer.timeout.connect(self.apply_filter)
        if owner_column is not None:
            table.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        # 줄 끝 단추 - 줄 강조(`widgets.RowHover`)가 있는 표만 (읽기 표는 다 있다).
        self.row_actions: Optional[RowActions] = (
            RowActions(self) if getattr(table, "row_hover", None) is not None else None)

    # -- 줄 정보 --
    def path_at(self, row: int) -> Optional[str]:
        item = self.table.item(row, self.path_column)
        if item is None:
            return None
        return item.data(FULL_PATH_ROLE) or item.text()

    def is_file_at(self, row: int) -> bool:
        item = self.table.item(row, self.path_column)
        return bool(item is not None and item.data(IS_FILE_ROLE))

    def owner_at(self, row: int) -> str:
        if self.owner_column is None:
            return ""
        item = self.table.item(row, self.owner_column)
        return (item.text() if item is not None else "").strip()

    def person_at(self, row: int) -> str:
        """그 줄의 주인이 사람 이름이면 그 이름 (찾는 중 · 없어짐이면 빈 글) - 사람별로 갈 수 있나."""

        owner = self.owner_at(row) if row >= 0 else ""
        return owner if self.on_owner is not None and widgets.is_person(owner) else ""

    def shown_rows(self) -> List[int]:
        """거르고 남아 보이는 줄들 (위에서부터)."""

        table = self.table
        return [row for row in range(table.rowCount()) if not table.isRowHidden(row)]

    # -- 거르기 --
    @property
    def filtering(self) -> bool:
        return bool(self.filter_text.strip()) or self.owner_pick is not None

    def set_filter(self, text: str) -> None:
        self.filter_text = text or ""
        self.apply_filter()

    def set_owner_pick(self, owners: Optional[Iterable[str]]) -> None:
        """이 주인들의 줄만 (None 이면 모두)."""

        self.owner_pick = None if owners is None else set(owners)
        self.apply_filter()

    def owner_counts(self) -> List[tuple]:
        """`[(주인, 줄 수)]` - 많은 주인부터. 아직 찾는 중('…')이면 그 글 그대로."""

        counts: Dict[str, int] = {}
        for row in range(self.table.rowCount()):
            if self.path_at(row):
                owner = self.owner_at(row)
                counts[owner] = counts.get(owner, 0) + 1
        return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))

    def apply_filter(self) -> None:
        """찾기 글 · 고른 주인에 맞지 않는 줄을 숨긴다. 표를 다 채운 뒤 · 주인이 온 뒤에도 부른다."""

        table = self.table
        if sip.isdeleted(table):
            return
        words = self.filter_text
        owners = self.owner_pick
        # 줄을 숨길 때마다 값에 맞추는 칸 폭을 다시 재지 않게 (`widgets.TableHold`).
        with widgets.TableHold(table):
            for row in range(table.rowCount()):
                path = self.path_at(row)
                if not path:
                    continue   # 머리 줄 · 빈 줄은 그대로
                owner = self.owner_at(row)
                keep = (owners is None or owner in owners) and filter_match(words, path, owner)
                if table.isRowHidden(row) == keep:
                    table.setRowHidden(row, not keep)
        self._show_filter_state()

    def _show_filter_state(self) -> None:
        """주인 단추 글 - `주인 고르기` / `주인 2명만`, 거르는 중이면 찾기 칸 툴팁에 남은 줄 수."""

        if self.owner_btn is not None and not sip.isdeleted(self.owner_btn):
            pick = self.owner_pick
            self.owner_btn.setText(i18n.t("paths.owner_pick.all") if pick is None
                                   else i18n.t("paths.owner_pick.some", count=len(pick)))
            self.owner_btn.setProperty("role", "open" if pick is None else "run")
            self.owner_btn.style().unpolish(self.owner_btn)
            self.owner_btn.style().polish(self.owner_btn)
        if self.filter_edit is not None and not sip.isdeleted(self.filter_edit):
            tip = i18n.t("paths.filter.tip")
            if self.filtering:
                tip = i18n.t("paths.filter.shown", shown=len(self.shown_rows()),
                             total=self.table.rowCount()) + "\n" + tip
            self.filter_edit.setToolTip(tip)

    def _on_header_clicked(self, column: int) -> None:
        """주인 칸 머리를 누르면 - 정렬은 Qt 가 그대로 하고, 그 아래에 주인 고르기."""

        if column == self.owner_column:
            header = self.table.horizontalHeader()
            x = header.sectionViewportPosition(column)
            self.pick_owners(header.mapToGlobal(QPoint(max(0, x), header.height())))

    def pick_owners(self, at: Optional[QPoint] = None) -> "OwnerPicker":
        """주인 고르기 창 - 주인마다 체크와 줄 수. 바꾸는 대로 표가 걸러진다."""

        if self.picker is not None and not sip.isdeleted(self.picker):
            self.picker.close()
        self.picker = OwnerPicker(self.owner_counts(), self.owner_pick, self.table)
        self.picker.changed.connect(self.set_owner_pick)
        if at is None:
            anchor = self.owner_btn if self.owner_btn is not None else self.table
            at = anchor.mapToGlobal(QPoint(0, anchor.height()))
        self.picker.move(at)
        self.picker.show()
        return self.picker

    # -- 채우기 (표를 다 채운 뒤에 부른다) --
    def start_owners(self, seen: Optional[Dict[str, str]] = None) -> None:
        """주인 칸을 아는 것은 바로, 모르는 것은 '…' 로 두고 작업 스레드에 맡긴다. `seen` 은 스캔이 본 주인
        `{경로: 이름}` - 답이 올 때까지, 그리고 끝내 못 읽으면 (닫힌 폴더 안) 그 이름이다. 그래도 묻는다 - 지금은
        없어진 자리일 수 있다."""

        table = self.table
        if self.owner_column is None:
            return
        missing = []
        gone = i18n.t("paths.owner.gone")
        # 칸을 하나씩 바꿀 때마다 표 전체 칸 폭을 다시 재지 않게 (`widgets.TableHold`).
        with widgets.TableHold(table):
            for row in range(table.rowCount()):
                path = self.path_at(row)
                if not path:
                    continue
                known = self.owners.known(path)
                shown = known if known not in (None, "?") else (seen or {}).get(path) or known
                item = QTableWidgetItem(shown if shown is not None else widgets.OWNER_WAITING)
                item.setData(FULL_PATH_ROLE, path)
                item.setData(widgets.CellDelegate.OWNER_ROLE, True)
                if self.on_owner is not None:
                    item.setToolTip(i18n.t("paths.owner.tip"))
                table.setItem(row, self.owner_column, item)
                if self.age_column is not None:
                    table.setItem(row, self.age_column, age_item(
                        path, self.owners.mtime(path), known is not None))
                if known is None:
                    missing.append(path)
                elif known == gone:
                    mark_gone_row(table, row, True)
        self.owners.request(missing)
        # 표를 새로 채웠다 - 찾기 글 · 고른 주인이 있으면 새 줄에도 (없으면 숨길 것이 없다).
        if self.filtering:
            self.apply_filter()

    def _fill_owner(self, path: str, name: str) -> None:
        """주인 하나가 왔다 - 그 경로의 칸에 쓴다.

        표(와 그 자식인 `OwnerLookup`)가 지워진 뒤에도 이미 줄 선 신호는 온다 - 받는 쪽이
        Qt 객체가 아니라 끊기지 않는다. 그때 지워진 표를 만지면 RuntimeError 가 슬롯 밖으로
        나가고, PyQt 는 그것을 qFatal 로 받아 **프로그램이 통째로 죽는다** (창을 닫거나 쪽을
        다시 그린 직후 주인을 찾던 중이면). 표가 없으면 할 일도 없다."""

        table = self.table
        if sip.isdeleted(table) or self.owner_column is None:
            return
        # 주인은 하나씩 온다 - 올 때마다 채우면 정렬을 켤 때마다 표 전체를 다시 줄 세우고 칸
        # 폭을 다시 재서(값에 맞추는 칸) 줄 수의 제곱만큼 일했다: run 500줄에 칸 크기 묻기
        # 349만 번, 43초 (2026-12-07 실기 `[SM W-GTKZQ-MMF5P]` - widgets.py sizeHint).
        # 잠깐 모았다가 한 번에 채운다.
        self._owner_pending[path] = name
        if self._owner_timer is None:
            self._owner_timer = QTimer(table)
            self._owner_timer.setSingleShot(True)
            self._owner_timer.setInterval(OWNER_FLUSH_MS)
            self._owner_timer.timeout.connect(self.flush_owners)
        if not self._owner_timer.isActive():
            self._owner_timer.start()

    def flush_owners(self) -> None:
        """모아 둔 주인을 칸에 쓴다 - 정렬은 한 번만 껐다 켠다."""

        pending, self._owner_pending = self._owner_pending, {}
        table = self.table
        if not pending or sip.isdeleted(table) or self.owner_column is None:
            return
        gone = i18n.t("paths.owner.gone")
        # 칸을 바꾸는 동안 줄이 다시 정렬되면 남은 줄을 건너뛴다. 또 값에 맞추는 칸이 있으면
        # 칸 하나 바꿀 때마다 표 전체 폭을 다시 쟀다 - 모아 채워도 줄 수의 제곱 (run 80줄 1.2초,
        # 2026-12-08). 둘 다 `TableHold` 가 멈추고 끝에 한 번만 한다.
        with widgets.TableHold(table):
            for row in range(table.rowCount()):
                item = table.item(row, self.owner_column)
                path = item.data(FULL_PATH_ROLE) if item is not None else None
                if path in pending:
                    if pending[path] != "?" or not widgets.is_person(item.text()):
                        item.setText(pending[path])      # 못 읽었으면 스캔이 본 이름을 둔다 (`start_owners`)
                    if self.age_column is not None:
                        table.setItem(row, self.age_column,
                                      age_item(path, self.owners.mtime(path), True))
                    mark_gone_row(table, row, pending[path] == gone)
        if self.filtering:
            self.apply_filter()   # 주인이 와서 고른 주인에 들거나 빠진 줄

    # -- 동작 --
    def _on_double_click(self, row: int, column: int) -> None:
        if column == self.owner_column and self.person_at(row):
            self.on_owner(self.person_at(row))
            return
        path = self.path_at(row)
        if path:
            open_terminal(path, self.is_file_at(row), self.table)

    def _on_menu(self, point) -> None:
        row = self.table.rowAt(point.y())
        path = self.path_at(row) if row >= 0 else None
        if not path:
            return
        menu = QMenu(self.table)
        extra = {}
        for action in self.menu_actions:
            label, call, shown = action[:3]
            if shown(row):
                extra[menu.addAction(label())] = call
        person = self.person_at(row)
        if person:
            extra[menu.addAction(i18n.t("paths.menu.person", name=person))] = (
                lambda _row, name=person: self.on_owner(name))
        if extra:
            menu.addSeparator()
        terminal = menu.addAction(i18n.t("paths.menu.terminal"))
        copy = menu.addAction(i18n.t("paths.menu.copy"))
        chosen = dialogs.pop_up(menu, self.table.viewport().mapToGlobal(point))
        if chosen in extra:
            extra[chosen](row)
        elif chosen is terminal:
            open_terminal(path, self.is_file_at(row), self.table)
        elif chosen is copy:
            QApplication.clipboard().setText(path)

    # -- 목록 넘기기 --
    def report_text(self) -> str:
        """남에게 넘길 목록 - 제목 줄, 칸 머리, 그리고 줄마다 칸 글과 **전체 경로**.

        경로를 맨 끝에 둔다 - 길이가 제각각이라 앞에 두면 다른 칸이 줄을 못 맞춘다."""

        table = self.table
        columns = [c for c in range(table.columnCount())
                   if c != self.path_column and not table.isColumnHidden(c)]
        heads = [self._header(c) for c in columns] + [i18n.t("paths.report.path")]
        rows = []
        for row in self.shown_rows():
            cells = []
            for column in columns:
                item = table.item(row, column)
                cells.append(item.text() if item is not None else "")
            rows.append(cells + [self.path_at(row) or ""])
        widths = [max([text_width(heads[i])] + [text_width(r[i]) for r in rows])
                  for i in range(len(columns))]

        def line(cells):
            return "  ".join(
                [cell + " " * (widths[i] - text_width(cell)) for i, cell in enumerate(cells[:-1])]
                + [cells[-1]]
            ).rstrip()

        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        out = [self._title(), i18n.t("paths.report.made", stamp=stamp)]
        if self.filtering:
            out.append(self.filter_note())
        out += ["", line(heads)]
        out += [line(cells) for cells in rows]
        return "\n".join(out) + "\n"

    def filter_note(self) -> str:
        """`거른 것: 찾기 'gds' · 주인 kim, lee - 40줄 가운데 12줄`."""

        parts = []
        if self.filter_text.strip():
            parts.append(i18n.t("paths.report.filter_text", text=self.filter_text.strip()))
        if self.owner_pick is not None:
            parts.append(i18n.t("paths.report.filter_owner", owners=", ".join(sorted(self.owner_pick)) or "-"))
        return i18n.t("paths.report.filtered", what=" · ".join(parts), shown=len(self.shown_rows()),
                      total=self.table.rowCount())

    def _header(self, column: int) -> str:
        item = self.table.horizontalHeaderItem(column)
        return item.text() if item is not None else ""

    def copy_report(self) -> None:
        QApplication.clipboard().setText(self.report_text())

    def show_list(self) -> "ListViewer":
        """표 전체를 글로 펼친 창을 띄운다 (창을 막지 않는다 - 표를 보며 같이 쓴다)."""

        from .. import usage_log

        usage_log.note(usage_log.LIST_VIEWED, self._kind())
        return self._show(self.report_text(), self._title(), self._file_stem())

    def _show(self, text: str, title: str, stem: str) -> "ListViewer":
        if self.viewer is not None:
            self.viewer.close()
            dialogs.dismiss(self.viewer)
        self.viewer = ListViewer(text, title, stem, self.table.window())
        self.viewer.show()
        self.viewer.raise_()
        return self.viewer

    def _kind(self) -> str:
        """어느 표인가 (`smvwp_<계정>_large` 의 끝) - 사용 기록에 계정 이름은 안 남긴다."""

        return self._file_stem().rsplit("_", 1)[-1]

    def save_report(self) -> Optional[Path]:
        from .. import usage_log

        target = save_text(self.table, self.report_text(), self._file_stem())
        if target is not None:
            usage_log.note(usage_log.LIST_SAVED, self._kind())
        return target

    # -- 주인별 정리 부탁 --
    def owner_groups(self) -> list:
        """`[(주인, [(KB, 경로), ...]), ...]` - 합이 큰 주인부터, 주인 안은 큰 것부터.

        아직 찾는 중('…')이거나 못 읽은('?') 것은 '주인 모름' 으로, 이미 없어진 것은 뺀다
        (부탁할 것이 없다)."""

        table = self.table
        gone, unknown = i18n.t("paths.owner.gone"), i18n.t("paths.owners.unknown")
        groups: Dict[str, list] = {}
        for row in self.shown_rows():
            path = self.path_at(row)
            if not path:
                continue
            owner_item = table.item(row, self.owner_column)
            owner = (owner_item.text() if owner_item is not None else "").strip()
            if owner == gone:
                continue
            if owner in ("", "…", "?"):
                owner = unknown
            size_item = table.item(row, self.size_column) if self.size_column is not None else None
            size_kb = int(getattr(size_item, "_value", None) or 0)
            groups.setdefault(owner, []).append((size_kb, path))
        ordered = []
        for owner, items in groups.items():
            items.sort(key=lambda pair: -pair[0])
            ordered.append((owner, items))
        # '주인 모름' 은 늘 맨 뒤 - 부탁할 사람이 아니다.
        ordered.sort(key=lambda pair: (pair[0] == unknown, -sum(kb for kb, _ in pair[1])))
        return ordered

    def owners_text(self) -> str:
        """주인마다 부탁 글 한 덩이 - 메신저·메일에 그 사람 몫만 떼어 붙이면 된다.

        이 도구는 아무것도 지우지 않는다. 글도 '정리하거나, 필요하면 알려 달라' 는 부탁이다."""

        from .. import formatting

        groups = self.owner_groups()
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        total = sum(kb for _owner, items in groups for kb, _ in items)
        count = sum(len(items) for _owner, items in groups)
        out = [self._title(), i18n.t("paths.report.made", stamp=stamp), "",
               i18n.t("paths.owners.head", people=len(groups), count=count,
                      size=formatting.format_kb(total)),
               i18n.t("paths.owners.note"), ""]
        for owner, items in groups:
            size = formatting.format_kb(sum(kb for kb, _ in items))
            out.append(i18n.t("paths.owners.person", owner=owner, count=len(items), size=size))
            out.append("  " + i18n.t("paths.owners.ask"))
            width = max(text_width(formatting.format_kb(kb)) for kb, _ in items)
            for kb, path in items:
                text = formatting.format_kb(kb)
                out.append("    " + " " * (width - text_width(text)) + text + "  " + path)
            out.append("")
        return "\n".join(out).rstrip() + "\n"

    def show_owners(self) -> "ListViewer":
        from .. import usage_log

        usage_log.note(usage_log.OWNERS_ASKED, f"{self._kind()}:{len(self.owner_groups())}")
        return self._show(self.owners_text(), f"{self._title()} - {i18n.t('paths.btn.owners')}",
                          f"{self._file_stem()}_owners")

    def bar(self, caption: QLabel) -> QHBoxLayout:
        """설명 줄과 같은 줄에 안내와 단추 - 1080 화면에서 표 자리를 한 줄 더 먹지 않게."""

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(caption, 1)
        # 경로 · 주인 찾기 - 예전 '두 번 누르면 터미널' 안내 글 자리 (그 말은 표 툴팁에 있다).
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(i18n.t("paths.filter.placeholder"))
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMinimumWidth(130)
        self.filter_edit.setMaximumWidth(220)
        self.filter_edit.setToolTip(i18n.t("paths.filter.tip"))
        self.filter_edit.textChanged.connect(self._on_filter_typed)
        row.addWidget(self.filter_edit)
        if self.owner_column is not None:
            self.owner_btn = QPushButton(i18n.t("paths.owner_pick.all"))
            self.owner_btn.setProperty("role", "open")
            self.owner_btn.setToolTip(i18n.t("paths.owner_pick.tip"))
            self.owner_btn.clicked.connect(lambda: self.pick_owners())
            row.addWidget(self.owner_btn)
        self.view_btn = QPushButton(i18n.t("paths.btn.view"))
        self.view_btn.setProperty("role", "open")
        self.view_btn.setToolTip(i18n.t("paths.btn.view_tip"))
        self.view_btn.clicked.connect(self.show_list)
        self.save_btn = QPushButton(i18n.t("paths.btn.save"))
        self.save_btn.setToolTip(i18n.t("paths.btn.save_tip"))
        self.save_btn.clicked.connect(self.save_report)
        row.addWidget(self.view_btn)
        row.addWidget(self.save_btn)
        self.owners_btn = None
        if self.size_column is not None:
            self.owners_btn = QPushButton(i18n.t("paths.btn.owners"))
            self.owners_btn.setProperty("role", "open")
            self.owners_btn.setToolTip(i18n.t("paths.btn.owners_tip"))
            self.owners_btn.clicked.connect(self.show_owners)
            row.addWidget(self.owners_btn)
        return row


    def _on_filter_typed(self, text: str) -> None:
        self.filter_text = text or ""
        self._filter_timer.start()   # 치는 동안 줄마다 다시 거르지 않게 잠깐 모은다


# 찾기 칸을 치고 멈춘 뒤 거르기까지 (ms).
FILTER_DELAY_MS = 200


class RowActions(QFrame):
    """마우스가 올라간 줄 끝에 뜨는 작은 단추 묶음 - 표마다 더한 동작 · 사람별 · 터미널 · 경로 복사.

    2026-12-21 사용자 "이걸 어떻게 써먹을까 - 이용자한테 어떻게 사용성이 다가올까". 터미널 · 경로 복사 ·
    run 트리는 우클릭과 두 번 누르기에만 있어 그것을 모르는 사람에게는 없는 기능이었다. 줄 위에 떠
    있는 띠라 칸 폭을 먹지 않는다 (맨 끝 칸 - 보통 '마지막 수정' - 을 잠깐 가린다). 줄 번호는 누르는
    순간의 것을 쓴다 - 정렬 · 거르기로 줄 내용이 바뀌어도 맞는다."""

    MARGIN = 6
    ICON = 15

    def __init__(self, paths: "PathTable"):
        table = paths.table
        super().__init__(table.viewport())
        self.setObjectName("rowActions")
        self._paths = paths
        self.row = -1
        self._extras = 0
        self._ink = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 2, 3, 2)
        layout.setSpacing(1)
        self.buttons: Dict[str, QToolButton] = {}
        for key, name, tip in (("owner", "user", ""), ("terminal", "term", "paths.menu.terminal"),
                               ("copy", "copy", "paths.menu.copy")):
            button = self._button(key, name)
            if tip:
                button.setToolTip(i18n.t(tip))
        self.buttons["owner"].clicked.connect(self._choose_owner)
        self.buttons["terminal"].clicked.connect(self._open_terminal)
        self.buttons["copy"].clicked.connect(self._copy)
        self.hide()
        table.row_hover.changed.connect(self.show_row)

    def _button(self, key: str, icon_name: str) -> QToolButton:
        button = QToolButton(self)
        button.setAutoRaise(True)
        button.setCursor(Qt.PointingHandCursor)
        button.setProperty("iconName", icon_name)
        self.layout().addWidget(button)
        self.buttons[key] = button
        return button

    def _sync_extras(self) -> None:
        """표가 나중에 더한 동작 (`menu_actions`) 을 맨 앞 단추로 - 늘어난 만큼만 만든다."""

        actions = self._paths.menu_actions
        while self._extras < len(actions):
            index = self._extras
            action = actions[index]
            button = QToolButton(self)
            button.setAutoRaise(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setProperty("iconName", action[3] if len(action) > 3 else "chev")
            button.clicked.connect(lambda _checked=False, at=index: self._run_extra(at))
            self.layout().insertWidget(index, button)
            self.buttons[f"extra{index}"] = button
            self._extras += 1
            self._ink = ""   # 새 단추에도 아이콘

    def _paint_icons(self) -> None:
        """아이콘은 지금 화면 색으로 - 라이트 · 다크를 바꾸면 다음에 뜰 때 다시 그린다."""

        if self._ink == theme.TEXT_MUTED:
            return
        self._ink = theme.TEXT_MUTED
        for button in self.buttons.values():
            button.setIcon(icons.icon(button.property("iconName") or "chev", theme.TEXT_MUTED, self.ICON))

    def show_row(self, row: int) -> None:
        """그 줄 끝에 - 줄이 없거나 경로가 없는 줄(머리 · 빈 줄)이면 숨긴다."""

        paths = self._paths
        table = paths.table
        if sip.isdeleted(table) or sip.isdeleted(self):
            return
        if row < 0 or row >= table.rowCount() or table.isRowHidden(row) or not paths.path_at(row):
            self.row = -1
            self.hide()
            return
        self.row = row
        self._sync_extras()
        for index, action in enumerate(paths.menu_actions):
            button = self.buttons[f"extra{index}"]
            button.setToolTip(action[0]())
            button.setVisible(bool(action[2](row)))
        person = paths.person_at(row)
        self.buttons["owner"].setVisible(bool(person))
        self.buttons["owner"].setToolTip(i18n.t("paths.menu.person", name=person) if person else "")
        self._paint_icons()
        self.adjustSize()
        viewport = table.viewport()
        top = table.rowViewportPosition(row)
        x = viewport.width() - self.width() - self.MARGIN
        y = top + (table.rowHeight(row) - self.height()) // 2
        self.move(max(0, x), max(0, y))
        self.show()
        self.raise_()

    def _run_extra(self, index: int) -> None:
        if self.row >= 0:
            self._paths.menu_actions[index][1](self.row)

    def _choose_owner(self) -> None:
        person = self._paths.person_at(self.row)
        if person:
            self._paths.on_owner(person)

    def _open_terminal(self) -> None:
        path = self._paths.path_at(self.row) if self.row >= 0 else None
        if path:
            open_terminal(path, self._paths.is_file_at(self.row), self._paths.table)

    def _copy(self) -> None:
        path = self._paths.path_at(self.row) if self.row >= 0 else None
        if path:
            QApplication.clipboard().setText(path)
_WILD = set("*?[")


def filter_match(text: str, *fields: str) -> bool:
    """찾기 글이 맞나 - 띄어 쓴 말마다 경로나 주인 어딘가에 들어 있어야 (대소문자 무시).

    `*` `?` 가 든 말은 와일드카드로 - 경로 전체나 경로의 한 마디(`/` 사이)에 맞으면 된다
    (`*.gds` 는 끝이 .gds 인 경로, `run_0?` 는 그런 폴더가 든 경로)."""

    words = (text or "").lower().split()
    if not words:
        return True
    values = [value.lower() for value in fields if value]
    for word in words:
        if _WILD & set(word):
            pieces = values + [part for value in values for part in value.split("/") if part]
            if not any(fnmatch.fnmatchcase(piece, word) for piece in pieces):
                return False
        elif not any(word in value for value in values):
            return False
    return True


class OwnerPicker(QFrame):
    """주인 고르기 - 주인마다 체크 상자와 줄 수, 위에 '모두' · '다 끄기'. 바꾸는 대로 `changed`.

    `changed(None)` 은 모두 (거르지 않음), `changed(집합)` 은 그 주인들만. 바깥을 누르면 닫힌다."""

    changed = pyqtSignal(object)

    def __init__(self, counts, chosen: Optional[Set[str]], parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("ownerPicker")
        self.setFrameShape(QFrame.StyledPanel)
        box = QVBoxLayout(self)
        box.setContentsMargins(8, 8, 8, 8)
        box.setSpacing(6)
        title = QLabel(i18n.t("paths.owner_pick.title"))
        title.setObjectName("sectionTitle")
        box.addWidget(title)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.all_btn = QPushButton(i18n.t("paths.owner_pick.every"))
        self.all_btn.clicked.connect(lambda: self._set_all(True))
        self.none_btn = QPushButton(i18n.t("paths.owner_pick.none"))
        self.none_btn.clicked.connect(lambda: self._set_all(False))
        buttons.addWidget(self.all_btn)
        buttons.addWidget(self.none_btn)
        buttons.addStretch(1)
        box.addLayout(buttons)
        self.list = QListWidget()
        self.list.setMinimumWidth(220)
        for owner, count in counts:
            item = QListWidgetItem(i18n.t("paths.owner_pick.row", owner=owner or "-", count=count))
            item.setData(Qt.UserRole, owner)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if chosen is None or owner in chosen else Qt.Unchecked)
            self.list.addItem(item)
        # 주인이 많아도 창이 화면을 넘지 않게 - 열둘까지 보이고 나머지는 굴린다.
        rows = min(12, max(1, self.list.count()))
        self.list.setFixedHeight(rows * max(22, self.list.sizeHintForRow(0)) + 6)
        self.list.itemChanged.connect(self._emit)
        box.addWidget(self.list)

    def chosen(self) -> Optional[Set[str]]:
        owners = [self.list.item(index) for index in range(self.list.count())]
        picked = {item.data(Qt.UserRole) for item in owners if item.checkState() == Qt.Checked}
        return None if len(picked) == len(owners) else picked

    def _set_all(self, on: bool) -> None:
        self.list.blockSignals(True)
        for index in range(self.list.count()):
            self.list.item(index).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.list.blockSignals(False)
        self._emit()

    def _emit(self, *_args) -> None:
        self.changed.emit(self.chosen())


def save_text(parent, text: str, file_stem: str) -> Optional[Path]:
    """글을 .txt 로 저장한다 (홈 폴더에 이름을 제안). 고른 곳, 안 골랐거나 못 썼으면 None."""

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    suggested = Path.home() / f"{file_stem}_{stamp}.txt"
    chosen, _ = QFileDialog.getSaveFileName(
        parent, i18n.t("paths.save.title"), str(suggested), "Text (*.txt)"
    )
    if not chosen:
        return None
    target = Path(chosen)
    try:
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        QMessageBox.warning(parent, i18n.t("paths.save.title"),
                            i18n.t("paths.save.failed", error=exc))
        return None
    return target


class ListViewer(QDialog):
    """경로 목록을 글로 보는 창 - 골라 긁기, 모두 복사, 파일로 저장.

    고정폭 글꼴에 줄 바꿈 없이 (칸이 줄을 맞춘다 - `text_width`). 고칠 수는 없다."""

    def __init__(self, text: str, title: str, file_stem: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title or i18n.t("paths.viewer.title"))
        self._file_stem = file_stem
        box = QVBoxLayout(self)
        heading = QLabel(title)
        heading.setObjectName("sectionTitle")
        heading.setWordWrap(True)
        box.addWidget(heading)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        # 앱 스타일시트의 글꼴이 위젯 글꼴을 덮는다 - 고정폭이 아니면 칸 줄이 어긋난다.
        self.text.setStyleSheet(
            'QPlainTextEdit { font-family: "DejaVu Sans Mono", "Liberation Mono", '
            '"D2Coding", "NanumGothicCoding", "Consolas", "Courier New", monospace; }')
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.text.setPlainText(text)
        box.addWidget(self.text, 1)

        row = QHBoxLayout()
        self.status = QLabel(i18n.t("paths.viewer.hint", count=max(0, len(text.splitlines()) - 4)))
        self.status.setObjectName("muted")
        row.addWidget(self.status, 1)
        self.copy_btn = QPushButton(i18n.t("paths.viewer.copy_all"))
        self.copy_btn.clicked.connect(self.copy_all)
        self.save_btn = QPushButton(i18n.t("paths.btn.save"))
        self.save_btn.setToolTip(i18n.t("paths.btn.save_tip"))
        self.save_btn.clicked.connect(self.save)
        close = QPushButton(i18n.t("common.close"))
        close.setProperty("role", "quiet")
        close.clicked.connect(self.close)
        for button in (self.copy_btn, self.save_btn, close):
            row.addWidget(button)
        box.addLayout(row)
        # 1080 화면 안에 들게 - 넓게, 높이는 화면의 3/4 까지.
        screen = QApplication.primaryScreen()
        height = int(screen.availableGeometry().height() * 0.75) if screen else 700
        self.resize(1100, min(720, height))

    def copy_all(self) -> None:
        QApplication.clipboard().setText(self.text.toPlainText())
        self.status.setText(i18n.t("paths.viewer.copied"))

    def save(self) -> Optional[Path]:
        target = save_text(self, self.text.toPlainText(), self._file_stem)
        if target is not None:
            self.status.setText(i18n.t("paths.viewer.saved", path=target))
        return target


def text_width(text: str) -> int:
    """고정폭 글꼴에서 차지하는 칸 수 - 한글은 두 칸이다 (`formatting.text_width`)."""

    from .. import formatting

    return formatting.text_width(text)


def age_item(path: str, mtime: Optional[float], looked: bool = True) -> QTableWidgetItem:
    """'마지막 수정' 칸 - '8개월 전', 오래 안 건드렸으면 알약. 정렬은 지난 날 수로.

    아직 보는 중이면 '…', 봤는데 모르면(없어짐·못 읽음) '-'."""

    from .. import people
    from . import widgets

    if not looked:
        item = widgets.NumericItem("…", None)
    elif mtime is None:
        item = widgets.NumericItem(i18n.t("common.none"), None)
    else:
        spot = people.Spot(people.KIND_FILE, path, "", 0, mtime)
        item = widgets.NumericItem(people.age_text(spot), spot.age_days())
        item.setToolTip(datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"))
        if spot.is_old():
            item.setData(widgets.CellDelegate.CHIP_ROLE, (item.text(), "stale"))
            item.setToolTip(item.toolTip() + "\n" + i18n.t("people.old_tip", days=people.OLD_DAYS))
    item.setData(FULL_PATH_ROLE, path)
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return item


def path_item(text: str, full_path: str, is_file: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setData(FULL_PATH_ROLE, full_path)
    if is_file:
        item.setData(IS_FILE_ROLE, True)
    return item


def fit_text_column(table, column: int, extra: int = 0) -> None:
    """칸 글이 잘리지 않게 칸을 넓힌다 (좁히지는 않는다). `extra` 는 막대 등 글 밖의 자리.

    실기의 글꼴이 개발 PC 보다 넓어 '1.2 T…' 처럼 단위가 잘렸다."""

    metrics = table.fontMetrics()
    widest = 0
    for row in range(table.rowCount()):
        item = table.item(row, column)
        if item is not None and item.text():
            widest = max(widest, metrics.horizontalAdvance(item.text()))
    header = table.horizontalHeaderItem(column)
    if header is not None:
        widest = max(widest, metrics.horizontalAdvance(header.text()) + 24 - extra)
    needed = widest + extra + 24
    if table.columnWidth(column) < needed:
        table.setColumnWidth(column, needed)
