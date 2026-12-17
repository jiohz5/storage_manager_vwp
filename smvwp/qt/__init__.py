"""화면 라이브러리(Qt 바인딩)를 한 곳에서 고른다 - PyQt5 또는 PySide6.

화면 코드는 `PyQt5` 를 직접 가져오지 않고 `smvwp.qt.QtCore` · `QtGui` · `QtWidgets` · `QtTest` · `sip` 에서
가져온다. 이름은 PyQt5 이름 그대로 쓴다 (`pyqtSignal`, `QtWidgets.QAction`, `sip.isdeleted`) - PySide6 이면
여기서 맞춰 준다:

| PyQt5 이름 | PySide6 |
|---|---|
| `QtCore.pyqtSignal` · `pyqtSlot` · `pyqtProperty` | `Signal` · `Slot` · `Property` |
| `QtWidgets.QAction` · `QActionGroup` · `QShortcut` | `QtGui` 에 있음 (Qt 6) |
| `sip.isdeleted(obj)` · `sip.delete(obj)` · `sip.unwrapinstance(obj)` | `shiboken6` 의 `isValid`(반대) · `delete` · `getCppPointer` |

**고르는 순서** - `STORAGE_MANAGER_QT` (환경변수가 먼저, 없으면 `~/.storage_manager_vwp/env` 의 같은 이름):

- `pyqt5` · `pyside6`: 그것만. 없으면 가져올 때 ImportError - 다른 것으로 몰래 넘어가지 않는다.
- 비었거나 `auto`: **PyQt5 가 있으면 PyQt5**, 없으면 PySide6 (2026-12-17 밤 사용자 "기본은 다시 qt5 로
  돌리고 내가 PySide6 로 setenv 하면서 테스트할게" - 그날 낮에 PySide6 먼저로 바꿨다가 실기에서 PySide6 만의
  오류 둘(그리기 중 예외 -> 세그폴트, 인스턴스로 꺼낸 enum)이 나와 되돌림). PySide6 는
  `setenv STORAGE_MANAGER_QT pyside6` 로.
- `settle` 은 auto 가 PySide6 를 골랐는데 PyQt5 도 있을 때 PySide6 창을 자식 프로세스에서 한 번 띄워 보고
  안 뜨면 PyQt5 로 바꾼다 - PyQt5 가 먼저인 지금은 그런 일이 없어 할 일이 없다 (PySide6 를 다시 기본으로
  할 때를 위해 남김). PySide6(Qt 6.5 부터)는 시스템 라이브러리 `libxcb-cursor` 가 있어야 뜨는데 이것은
  pip 으로 넣을 수 없다 (DESIGN.md 3부).

이 모듈은 Qt 를 가져오지 않고 고르기만 한다 - 진단이 Qt 없이도 돈다.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping, Optional, Tuple

ENV = "STORAGE_MANAGER_QT"
PYQT5 = "PyQt5"
PYSIDE6 = "PySide6"
NAMES = {"pyqt5": PYQT5, "pyside6": PYSIDE6}
AUTO_ORDER = (PYQT5, PYSIDE6)

# PySide6 에서 이름이 바뀐 것 · 옮긴 것 (모듈 이름 -> {PyQt5 이름: PySide6 이름})
_RENAMED = {PYSIDE6: {"QtCore": {"pyqtSignal": "Signal", "pyqtSlot": "Slot", "pyqtProperty": "Property"}}}
_MOVED = {PYSIDE6: {"QtWidgets": {"QAction": "QtGui", "QActionGroup": "QtGui", "QShortcut": "QtGui"}}}


def setting(environ: Optional[Mapping[str, str]] = None,
            home: Optional[Path] = None) -> Tuple[Optional[str], Optional[Path]]:
    """사람이 적은 값 그대로와 그것이 적힌 env 파일 - 환경변수면 (값, None), 아무 데도 없으면 (None, None)."""

    environ = os.environ if environ is None else environ
    value = (environ.get(ENV) or "").strip()
    if value:
        return value, None
    value = (_env_file_value(home) or "").strip()
    if value:
        from .. import paths

        return value, paths.pointer_dir(home) / "env"
    return None, None


def wanted(environ: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> str:
    """사람이 고른 것 - `pyqt5` · `pyside6` · `auto` (모르는 값은 `auto`)."""

    value = (setting(environ, home)[0] or "").lower()
    return value if value in NAMES else "auto"


def _env_file_value(home: Optional[Path]) -> Optional[str]:
    try:
        from .. import paths

        path = paths.pointer_dir(home) / "env"
        if not path.is_file():
            return None
        value = None
        for line in path.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if text.startswith("export "):
                text = text[len("export "):].lstrip()
            name, sep, rest = text.partition("=")
            if sep and name.strip() == ENV and not text.startswith("#"):
                value = rest.strip().strip("\"'")
        return value
    except (OSError, UnicodeDecodeError):
        return None


def installed(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def choose(environ: Optional[Mapping[str, str]] = None, home: Optional[Path] = None,
           present=installed) -> Optional[str]:
    """쓸 바인딩 이름 (`PyQt5` · `PySide6`), 고를 것이 없으면 None. 가져오지는 않는다."""

    picked = wanted(environ, home)
    if picked != "auto":
        return NAMES[picked]
    return next((name for name in AUTO_ORDER if present(name)), None)


BINDING: Optional[str] = choose()

# 판을 적은 설치 기록(dist-info)의 이름 - PySide6 는 Essentials 만 깔렸을 수도 있다.
_DISTRIBUTIONS = {PYQT5: ("PyQt5",), PYSIDE6: ("PySide6", "PySide6_Essentials")}


def installed_version(name: str) -> Optional[str]:
    """설치 기록에 적힌 판 ('6.9.3'), 모르면 None - Qt 를 가져오지 않는다 (`versions` 는 가져와서 읽는다)."""

    from importlib import metadata

    for dist in _DISTRIBUTIONS.get(name, (name,)):
        try:
            found = metadata.version(dist)
        except Exception:  # 기록 없음 · 깨진 기록 - 다음 이름으로
            continue
        if found:
            return found
    return None


def choice(environ: Optional[Mapping[str, str]] = None, home: Optional[Path] = None,
           present=None, version=None) -> dict:
    """무엇으로 띄울지와 까닭 - run.csh 가 띄울 때마다 찍는 점검 줄 (`diagnostics.format_choice`).

    Qt 를 가져오지 않는다 (찾기 · 설치 기록만): 띄울 때마다 도는 점검이 느려지지 않게, 그리고
    한 프로세스에 Qt 5 와 Qt 6 이 함께 올라가지 않게. `installed` 는 이름 -> 판 ("" = 판 모름,
    None = 없음)."""

    present = installed if present is None else present
    version = installed_version if version is None else version
    value, env_file = setting(environ, home)
    found = {name: ((version(name) or "") if present(name) else None) for name in AUTO_ORDER}
    return {"picked": choose(environ, home, present=present), "wanted": wanted(environ, home),
            "value": value, "env_file": env_file, "installed": found}


# 창을 띄워 보는 자식 - 화면 플러그인(xcb)까지 실제로 불러 본다 (`diagnostics.check_display_platform` 과 같은 것).
PROBE_SECONDS = 30


def can_show(binding: str, run: Callable = subprocess.run) -> Optional[str]:
    """`binding` 으로 창(QApplication)이 뜨나 - 뜨면 None, 안 뜨면 까닭 한 줄. 자식 프로세스에서 본다."""

    code = (f"import sys; from {binding}.QtWidgets import QApplication; "
            "app = QApplication(['probe']); sys.exit(0)")
    try:
        done = run([sys.executable, "-c", code], capture_output=True, timeout=PROBE_SECONDS, check=False)
    except subprocess.TimeoutExpired:
        return f"{PROBE_SECONDS}초 안에 안 뜸"
    except OSError as exc:
        return f"시험 프로세스를 못 띄움: {exc}"
    if done.returncode == 0:
        return None
    lines = [line.strip() for line in (done.stderr or b"").decode("utf-8", "replace").splitlines()
             if line.strip()]
    # Qt 6.5 부터 첫 줄은 경고일 때가 많다 - xcb-cursor 를 말한 줄, 없으면 마지막 줄
    reason = next((line for line in lines if "xcb-cursor" in line), lines[-1] if lines else "")
    return reason or f"끝 코드 {done.returncode}"


def settle(environ: Optional[Mapping[str, str]] = None, home: Optional[Path] = None,
           present=installed, probe: Callable[[str], Optional[str]] = can_show) -> Optional[str]:
    """창을 띄우기 직전에 한 번 - auto 가 PySide6 를 골랐는데 이 장비에서 PySide6 창이 안 뜨고
    PyQt5 가 있으면 PyQt5 로 바꾼다. 바꿨으면 그 까닭, 아니면 None.

    사람이 이름을 적었으면(`pyside6`) 묻지 않는다 - 다른 것으로 몰래 넘어가지 않는다. 둘 중 하나만
    있으면 고를 것이 없으니 띄워 보지도 않는다 (띄울 때마다 1초쯤 드는 시험은 둘 다 있을 때만)."""

    global BINDING
    if BINDING != PYSIDE6 or wanted(environ, home) != "auto" or not present(PYQT5):
        return None
    if any(name == PYSIDE6 or name.startswith(PYSIDE6 + ".") for name in sys.modules):
        return None     # 이미 불러왔다 - 한 프로세스에 Qt 5 와 Qt 6 을 함께 올리지 않는다
    reason = probe(PYSIDE6)
    if reason is None:
        return None
    BINDING = PYQT5
    return reason


def _require() -> str:
    if BINDING is None:
        raise ImportError("화면 라이브러리가 없습니다 - PyQt5 또는 PySide6 가 필요합니다 "
                          f"(고르는 값 {ENV}={wanted()})")
    return BINDING


def module(name: str):
    """`QtCore` 같은 하위 모듈 - 고른 바인딩의 것."""

    return importlib.import_module(f"{_require()}.{name}")


def attribute(module_name: str, name: str):
    """`smvwp.qt.<module_name>` 에서 `name` 을 꺼낼 때 (각 하위 모듈의 `__getattr__`)."""

    if name.startswith("__"):
        raise AttributeError(name)
    binding = _require()
    home = _MOVED.get(binding, {}).get(module_name, {}).get(name, module_name)
    real = _RENAMED.get(binding, {}).get(home, {}).get(name, name)
    try:
        return getattr(module(home), real)
    except AttributeError:
        raise AttributeError(f"{binding}.{home} 에 {real} 이 없습니다") from None


def signal_connected(obj, name: str) -> bool:
    """`obj` 의 시그널 `name` 에 받는 쪽이 붙어 있나.

    PyQt5 의 `obj.receivers(obj.signal)` 은 PySide6 가 안 받고 (문자열 서명만), PySide6 의 문자열은
    PyQt5 가 안 받는다 - 둘 다 있는 `isSignalConnected(QMetaMethod)` 로 본다."""

    core = module("QtCore")
    meta = obj.metaObject()
    wanted_name = name.encode()
    for index in range(meta.methodCount()):
        method = meta.method(index)
        if (method.methodType() == core.QMetaMethod.Signal and method.name().data() == wanted_name
                and obj.isSignalConnected(method)):
            return True
    return False


def versions(binding: Optional[str] = None) -> Tuple[str, str]:
    """(바인딩 판, Qt 판) - 예: ("5.15.9", "5.15.2"), ("6.9.3", "6.9.3"). 가져와서 읽는다."""

    binding = binding or _require()
    core = importlib.import_module(f"{binding}.QtCore")
    if binding == PYQT5:
        return core.PYQT_VERSION_STR, core.QT_VERSION_STR
    return importlib.import_module(binding).__version__, core.qVersion()


def describe() -> str:
    """'PyQt5 5.15.9 (Qt 5.15.2)' - 고른 것과 판."""

    try:
        binding_version, qt_version = versions()
    except Exception as exc:  # 진단 줄 - 못 읽어도 까닭을 남긴다
        return f"{BINDING or '없음'} ({type(exc).__name__}: {exc})"
    return f"{BINDING} {binding_version} (Qt {qt_version})"
