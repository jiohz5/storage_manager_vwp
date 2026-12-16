"""최소 진단: Python 버전, 필요 표준 모듈, 화면 라이브러리(PyQt5 · PySide6), 데이터 디렉터리 쓰기 권한.

기존 구현의 `run.csh --diagnose` / `runtime_check.py` / `verify_environment.py`
역할을 개념만 이어받아 훨씬 단순하게 하나로 합쳤다 (DESIGN.md 2부 3절
"진단과 실행이 한 번의 호출로 끝나는 느낌"). run.csh는 이 모듈을
`python -m smvwp.diagnostics`로 호출해 사전 점검 후 바로 앱을 띄운다.
"""

from __future__ import annotations

import importlib
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import paths

REQUIRED_PYTHON = (3, 12)

# phase 1이 실제로 쓰는 표준 라이브러리만 나열한다 (필요 이상으로 점검을
# 늘리지 않는다).
REQUIRED_MODULES: Sequence[str] = (
    "json",
    "sqlite3",
    "subprocess",
    "dataclasses",
    "uuid",
    "argparse",
    "threading",
)


def check_python_version(version_info=None) -> dict:
    version_info = version_info or sys.version_info
    current = (version_info[0], version_info[1])
    ok = current >= REQUIRED_PYTHON
    return {
        "ok": ok,
        "current": f"{version_info[0]}.{version_info[1]}.{version_info[2]}",
        "required": f"{REQUIRED_PYTHON[0]}.{REQUIRED_PYTHON[1]}+",
    }


def check_modules(module_names: Sequence[str] = REQUIRED_MODULES) -> dict:
    result = {}
    for name in module_names:
        try:
            importlib.import_module(name)
            result[name] = {"ok": True, "error": None}
        except ImportError as exc:
            result[name] = {"ok": False, "error": str(exc)}
    return result


def check_pyqt5() -> dict:
    """고른 화면 라이브러리(`smvwp.qt` - PyQt5 또는 PySide6)를 불러 본다. 이름은 예전 그대로 둔다."""

    from . import qt

    binding = qt.choose()
    if binding is None:
        return {"available": False, "binding": None,
                "error": "PyQt5 · PySide6 둘 다 없습니다"}
    try:
        # 모듈 전체를 불러 봐야 빠진 조각(.so)까지 드러난다 - 쓰지는 않는다.
        if binding == qt.PYQT5:
            importlib.import_module("PyQt5.Qt")
        else:
            for name in ("QtCore", "QtGui", "QtWidgets"):
                importlib.import_module(f"{binding}.{name}")
        binding_version, qt_version = qt.versions(binding)
    except ImportError as exc:
        return {"available": False, "binding": binding, "error": str(exc)}
    except Exception as exc:  # pragma: no cover - 방어적 처리
        return {"available": False, "binding": binding, "error": f"{binding} import 중 오류: {exc}"}
    return {"available": True, "binding": binding, "pyqt_version": binding_version,
            "qt_version": qt_version}


def check_qt_choice() -> dict:
    """무엇으로 띄울지 (`qt.choice`) - Qt 를 가져오지 않아 run.csh 의 빠른 점검에도 넣는다. 못 읽어도 점검은 돈다."""

    from . import qt

    try:
        return qt.choice()
    except Exception as exc:  # 점검 줄 하나 - 까닭만 남긴다
        return {"error": f"{type(exc).__name__}: {exc}"}


def format_choice(choice: dict) -> list:
    """'화면 라이브러리: PySide6 6.9.3 (STORAGE_MANAGER_QT 안 정함 = auto · PyQt5 없음)' - 띄울 것이 맨 앞.

    auto 면 다른 것으로 바꾸는 한 줄을 붙이고, 둘 다 있으면 PySide6 창이 안 뜰 때 PyQt5 로 넘어간다고
    (`qt.settle`). 고른 것이 없으면 창을 못 띄운다고."""

    from . import qt

    if choice.get("error"):
        return [f"화면 라이브러리: 모름 ({choice['error']})"]
    found = choice.get("installed") or {}

    def named(name: str) -> str:
        return f"{name} {found[name]}" if found.get(name) else name

    value = choice.get("value")
    if value is None:
        how = f"{qt.ENV} 안 정함 = auto"
    else:
        how = f"{qt.ENV}={value}"
        if choice.get("env_file"):
            how += f" ({choice['env_file']})"
        if choice.get("wanted") == "auto" and value.lower() != "auto":
            how += " - 모르는 값이라 auto"
    picked = choice.get("picked")
    others = [name for name in qt.AUTO_ORDER if name != picked]
    have = [name for name in others if found.get(name) is not None]
    if picked is None:
        return [f"화면 라이브러리: 없음 ({how} · PyQt5 · PySide6 둘 다 없음) - 창을 못 띄웁니다"]
    if found.get(picked) is None:
        lines = [f"화면 라이브러리: {picked} 없음 ({how}) - 창을 못 띄웁니다"]
        lines += [f"    {named(name)} 는 있음 - 그것으로: setenv {qt.ENV} {name.lower()}" for name in have]
        return lines
    rest = " · ".join(f"{named(name)} 도 있음" if name in have else f"{name} 없음" for name in others)
    lines = [f"화면 라이브러리: {named(picked)} ({how} · {rest})"]
    if choice.get("wanted") == "auto":
        if picked == qt.PYSIDE6 and qt.PYQT5 in have:
            lines.append("    PySide6 창이 이 장비에서 안 뜨면 PyQt5 로 넘어갑니다 (띄울 때 한 번 시험)")
        lines += [f"    {name} 로 띄우려면: setenv {qt.ENV} {name.lower()}" for name in have]
    return lines


def check_display_platform() -> dict:
    """플랫폼 플러그인이 실제로 로드되는지 확인한다.

    import만 성공하고 창은 못 뜨는 경우가 있다. 리눅스에서 흔한 두 가지:
    DISPLAY가 비어 있거나(원격 세션 밖에서 실행),
    `Could not load the Qt platform plugin "xcb" ... even though it was found`
    (플러그인 파일은 있는데 그것이 의존하는 시스템 .so가 없음).

    실행 시점이 아니라 `--diagnose`에서 잡아야 한다. 반입된 장비에서 창이 안
    뜨는 이유를 짐작으로 찾게 두면 안 된다.

    실제로 QApplication을 만들어 보되 **별도 프로세스**에서 시도한다 -
    플러그인 로드 실패는 파이썬 예외가 아니라 abort로 끝나는 경우가 있어
    같은 프로세스에서 하면 진단 자체가 죽는다.
    """

    if sys.platform in ("win32", "darwin"):
        return {"checked": False, "ok": True, "reason": "이 OS에서는 점검 생략", "missing": []}

    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return {
            "checked": True,
            "ok": False,
            "reason": "DISPLAY가 비어 있습니다 (원격 세션 안에서 실행해야 합니다)",
            "missing": [],
        }

    from . import qt

    binding = qt.choose() or qt.PYQT5
    probe = (
        "import sys;"
        f"from {binding}.QtWidgets import QApplication;"
        "app = QApplication(['probe']);"
        "sys.exit(0)"
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:  # pragma: no cover
        return {"checked": True, "ok": False, "reason": str(exc), "missing": []}

    if completed.returncode == 0:
        return {"checked": True, "ok": True, "reason": None, "missing": []}

    stderr = (completed.stderr or b"").decode("utf-8", errors="replace").strip()
    return {
        "checked": True,
        "ok": False,
        "reason": _plugin_reason(stderr) if stderr else f"exit={completed.returncode}",
        "missing": _missing_platform_libraries(binding),
        "binding": binding,
    }


def _plugin_reason(stderr: str) -> str:
    """Qt 가 남긴 첫 줄 - 다만 `xcb-cursor` 를 말한 줄이 있으면 그 줄 (Qt 6.5 부터 첫 줄은 경고일 때가 많다)."""

    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return next((line for line in lines if "xcb-cursor" in line), lines[0] if lines else "")


def _missing_platform_libraries(binding: Optional[str] = None) -> list:
    """xcb 플러그인이 못 찾는 공유 라이브러리 목록 (`ldd` 사용).

    `ldd`가 없거나 플러그인 경로를 못 찾으면 빈 목록을 돌려준다 - 추측한
    이름을 지어내지 않는다."""

    import importlib.util

    binding = binding or "PyQt5"
    try:
        spec = importlib.util.find_spec(binding)
    except (ImportError, ValueError):
        return []
    if spec is None or not spec.submodule_search_locations:
        return []
    package = Path(list(spec.submodule_search_locations)[0])
    # PyQt5 휠은 Qt5/ 아래, PySide6 는 Qt/ 아래
    candidates = [package / folder / "plugins" / "platforms" / "libqxcb.so" for folder in ("Qt5", "Qt")]
    plugin = next((path for path in candidates if path.exists()), None)
    if plugin is None:
        return []
    try:
        completed = subprocess.run(
            ["ldd", str(plugin)], capture_output=True, timeout=20, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    output = (completed.stdout or b"").decode("utf-8", errors="replace")
    return [
        line.split("=>")[0].strip()
        for line in output.splitlines()
        if "not found" in line
    ]


def check_data_dir(data_dir: Optional[Path]) -> dict:
    if data_dir is None:
        # 미지정은 실패가 아니다. GUI가 최초 실행 때 한 번 물어보도록 설계했고,
        # 설치 중 --diagnose를 돌리는 시점에는 아직 안 정한 것이 정상이다.
        # 여기서 FAIL을 내면 정상 설치 중인 사용자가 뭔가 잘못된 줄 안다.
        # (cron은 이야기가 다르지만, 그건 setup_cron.csh가 따로 막는다.)
        return {"configured": False, "ok": True, "path": None, "error": None}
    try:
        paths.ensure_writable(data_dir)
    except paths.DataDirError as exc:
        return {
            "configured": True, "ok": False, "path": str(data_dir),
            "error": str(exc), "filesystem": None, "network": False,
        }

    # 쓸 수 있다고 안전한 것은 아니다. 네트워크 파일시스템 위면 SQLite가
    # 조용히 깨질 수 있으므로(WAL은 NFS에서 동작하지 않는다) 반드시 알린다.
    # 여기서 FAIL로 만들지는 않는다 - 프로그램은 DELETE 저널로 물러서서
    # 계속 돌고, 사람이 옮길 때까지 경고만 띄우는 것이 맞다.
    fs_type = paths.filesystem_type(data_dir)

    # 실제로 어떤 journal 모드로 열려 있는지도 본다. 이 값은 DB 파일에 영구
    # 저장되므로, 예전에 WAL 로 만들어진 DB는 다른 프로세스가 붙어 있는 한
    # DELETE 로 안 바뀐다 - 그러면 NFS 위에서 WAL 인 채로 도는 최악이 된다.
    # 조용히 그 상태로 남지 않도록 진단이 드러낸다.
    modes = {}
    try:
        from . import scan_store, store

        # 이름 검색은 DB 가 아니다 (`search_index` - gzip 글 파일).
        for label, module in (
            ("samples.db", store),
            ("detail_scan.db", scan_store),
        ):
            mode = module.journal_mode(data_dir)
            if mode:
                modes[label] = mode
    except Exception:  # pragma: no cover - 진단이 실패로 끝나면 안 된다
        modes = {}

    # 어떤 엔진으로 재고 있는지. 밤 스캔이 빠르거나 느린 이유를 가를 때 가장
    # 먼저 봐야 하는 값인데, 설정 파일을 열어 보기 전에는 알 수 없었다.
    engine = None
    walker_exact = None
    try:
        from . import config as config_module
        from . import walker

        engine = config_module.load_config(data_dir).settings.scan_engine
        walker_exact = walker.HAVE_ST_BLOCKS
    except Exception:  # pragma: no cover - 진단이 실패로 끝나면 안 된다
        engine = None

    return {
        "configured": True, "ok": True, "path": str(data_dir), "error": None,
        "filesystem": fs_type,
        "network": paths.is_network_filesystem(data_dir),
        "journal_modes": modes,
        "scan_engine": engine,
        "walker_exact_sizes": walker_exact,
    }


def run_diagnostics(
    data_dir: Optional[Path] = None,
    version_info=None,
    include_pyqt5: bool = True,
) -> dict:
    python_result = check_python_version(version_info)
    modules_result = check_modules()
    pyqt5_result = check_pyqt5() if include_pyqt5 else {"available": None, "skipped": True}
    # PyQt5를 불러올 수 있을 때만 화면 점검이 의미가 있다 (같은 원인으로 오류를
    # 두 번 찍지 않는다).
    display_result = (
        check_display_platform()
        if pyqt5_result.get("available")
        else {"checked": False, "ok": True, "reason": None, "missing": []}
    )
    data_dir_result = check_data_dir(data_dir)
    qt_choice = check_qt_choice() if include_pyqt5 else None

    modules_ok = all(item["ok"] for item in modules_result.values())
    # PyQt5 실패는 GUI를 못 띄운다는 뜻이지만, --diagnose 자체는 정보 제공이
    # 목적이므로 overall ok 판정에는 Python 버전/모듈/데이터 디렉터리만 반영하고
    # PyQt5는 별도 경고로 취급한다 (CLI 진단은 GUI 없이도 유용해야 함).
    overall_ok = python_result["ok"] and modules_ok and data_dir_result["ok"]

    return {
        "ok": overall_ok,
        "python": python_result,
        "modules": modules_result,
        "pyqt5": pyqt5_result,
        "qt_choice": qt_choice,
        "display": display_result,
        "data_dir": data_dir_result,
    }


def format_report(result: dict) -> str:
    lines = []
    python = result["python"]
    lines.append(
        f"Python: {python['current']} (필요: {python['required']}) - "
        f"{'OK' if python['ok'] else 'FAIL'}"
    )
    for name, info in result["modules"].items():
        status = "OK" if info["ok"] else f"FAIL ({info['error']})"
        lines.append(f"모듈 {name}: {status}")
    pyqt5 = result["pyqt5"]
    label = pyqt5.get("binding") or "PyQt5"
    choice = result.get("qt_choice")
    if choice:
        lines.extend(format_choice(choice))
    if pyqt5.get("skipped"):
        if not choice:
            lines.append("화면 라이브러리: 점검 생략")
    elif pyqt5.get("available"):
        lines.append(f"{label}: {pyqt5['pyqt_version']} / Qt {pyqt5['qt_version']} - OK")
    else:
        lines.append(f"{label}: 사용 불가 ({pyqt5.get('error')})")
    display = result.get("display") or {}
    if display.get("checked"):
        if display.get("ok"):
            lines.append("화면 플러그인: OK")
        else:
            lines.append(f"화면 플러그인: 사용 불가 ({display.get('reason')})")
            for name in display.get("missing") or []:
                lines.append(f"    없는 라이브러리: {name}")
            if "DISPLAY" in (display.get("reason") or ""):
                lines.append("    원격 데스크톱(DCV 등) 세션 안에서 실행하세요.")
            elif _needs_xcb_cursor(display):
                lines.extend(XCB_CURSOR_HELP)
            else:
                lines.append("    자세한 원인: QT_DEBUG_PLUGINS=1 로 다시 실행")

    data_dir = result["data_dir"]
    if not data_dir["configured"]:
        lines.append("데이터 디렉터리: 미지정 (정상 - 최초 실행 시 GUI에서 지정합니다)")
    elif data_dir["ok"]:
        fs_type = data_dir.get("filesystem")
        suffix = f" ({fs_type})" if fs_type else ""
        lines.append(f"데이터 디렉터리: {data_dir['path']} - 쓰기 OK{suffix}")
        for label, mode in sorted((data_dir.get("journal_modes") or {}).items()):
            lines.append(f"  └ {label}: journal={mode}")
        engine = data_dir.get("scan_engine")
        if engine:
            lines.append(f"  └ 상세 스캔 엔진: {engine}")
            if engine == "python" and data_dir.get("walker_exact_sizes") is False:
                # 이 환경에서는 st_blocks 가 없어 크기가 근사값이다. 리눅스에서는
                # 나지 않는 경고지만, 개발 PC 에서 숫자가 다르다고 놀라지 않게 한다.
                lines.append(
                    "      st_blocks를 지원하지 않는 환경이라 크기가 근사값입니다 "
                    "(리눅스에서는 du와 정확히 일치합니다)"
                )
        if data_dir.get("network") and any(
            str(mode).lower() == "wal"
            for mode in (data_dir.get("journal_modes") or {}).values()
        ):
            lines.append(
                "  └ 위험: 네트워크 파일시스템 위인데 WAL 로 열려 있습니다. "
                "다른 프로세스(cron/GUI/알림기)를 모두 멈춘 뒤 다시 열어야 "
                "DELETE 로 바뀝니다."
            )
        if data_dir.get("network"):
            lines.append(
                "  └ 경고: 네트워크 파일시스템 위입니다. SQLite WAL은 여기서 "
                "동작하지 않아 DB가 손상될 수 있습니다."
            )
            lines.append(
                "     지금은 안전한 방식(DELETE 저널)으로 물러서서 돌지만 느립니다. "
                "**서버 로컬 디스크로 옮기세요.**"
            )
    else:
        lines.append(f"데이터 디렉터리: {data_dir['path']} - 오류: {data_dir['error']}")

    lines.append(f"종합 결과: {'OK' if result['ok'] else 'FAIL'}")

    # PyQt5는 종합 판정에 넣지 않는다 (수집 전용 CLI는 PyQt5 없이도 동작해야
    # 하므로). 다만 그대로 두면 "PyQt5 사용 불가 + 종합 OK"가 나란히 찍혀
    # 모순처럼 보이므로, 무엇이 되고 무엇이 안 되는지 한 줄로 못박는다.
    if not pyqt5.get("skipped") and not pyqt5.get("available"):
        lines.append(
            f"  └ 단, {label}가 없어 GUI는 실행할 수 없습니다. "
            "수집 전용 CLI(smvwp_cli.py collect / scan)는 사용 가능합니다."
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 창의 '진단' 단추 - 같은 점검을 자식 프로세스에서
# ---------------------------------------------------------------------------

# 앱 폴더 (`smvwp/` 의 부모) - 자식이 `-m smvwp.diagnostics` 를 찾는 곳.
APP_ROOT = Path(__file__).resolve().parent.parent
# 화면 플러그인 시험(30초)과 NFS 위 DB 를 다 기다려도 이 안에는 끝난다.
CHILD_TIMEOUT_SECONDS = 120
# 자식이 비정상으로 끝났을 때 보여 줄 표준 오류 끝줄 수.
CHILD_STDERR_LINES = 12


@dataclass
class ChildReport:
    """자식 프로세스 진단의 결과 - `ok` 가 None 이면 점검이 끝나지 못했다 (신호 · 시간 넘김 · 못 띄움)."""

    ok: Optional[bool]
    text: str
    returncode: Optional[int] = None
    seconds: float = 0.0

    @property
    def problems(self) -> list:
        """손볼 줄 - FAIL · 사용 불가 · 오류 · 위험 · 경고 (칩의 수)."""

        marks = ("FAIL", "사용 불가", "오류:", "위험:", "경고:")
        return [line.strip() for line in self.text.splitlines()
                if any(mark in line for mark in marks) and not line.startswith("종합 결과")]


def child_command(data_dir: Optional[Path], python: Optional[str] = None) -> list:
    command = [python or sys.executable, "-m", "smvwp.diagnostics"]
    if data_dir is not None:
        command += ["--data-dir", str(data_dir)]
    return command


def run_in_child(data_dir: Optional[Path], python: Optional[str] = None,
                 timeout: float = CHILD_TIMEOUT_SECONDS, runner: Callable = subprocess.run) -> ChildReport:
    """창의 '진단' 단추 - `run_diagnostics` 를 **자식 프로세스**(`python -m smvwp.diagnostics`)에서.

    2026-12-16 실기: PySide6 창에서 '진단' 을 누르자 창이 `Segmentation fault (core dumped)` 로
    꺼졌다. 예전에는 창 프로세스의 화면 스레드에서 점검을 다 했다 - Qt 를 한 번 더 띄우는
    자식 시험(30초까지), NFS 위 DB 두 개 열기, 데이터 폴더 쓰기 시험. 그동안 창은 굳고, 점검이
    무엇에 걸리든 창이 함께 죽었다. 이제 창은 답(글)만 받는다: 자식이 죽어도 '점검 프로세스가
    신호 11 로 끝남' 한 줄이 되고 창은 그대로다. 작업 스레드에서 부른다 (`gui.diagnostics_dialog`)."""

    started = time.monotonic()
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        done = runner(child_command(data_dir, python), cwd=str(APP_ROOT), env=env,
                      capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return ChildReport(None, f"점검이 {timeout:.0f}초 안에 끝나지 않았습니다 "
                                 "(NFS 데이터 폴더나 화면 플러그인 시험이 걸렸을 수 있음)",
                           None, time.monotonic() - started)
    except OSError as exc:
        return ChildReport(None, f"점검 프로세스를 띄우지 못했습니다: {exc}", None,
                           time.monotonic() - started)
    seconds = time.monotonic() - started
    out = _decoded(done.stdout).rstrip()
    code = done.returncode
    if code in (0, 1):
        return ChildReport(code == 0, out, code, seconds)
    lines = [out] if out else []
    lines.append(f"점검 프로세스가 비정상으로 끝났습니다: {_exit_text(code)}")
    tail = [line for line in _decoded(done.stderr).splitlines() if line.strip()][-CHILD_STDERR_LINES:]
    lines += ["    " + line for line in tail]
    return ChildReport(None, "\n".join(lines), code, seconds)


def _decoded(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    return raw.decode("utf-8", errors="replace")


def _exit_text(code: int) -> str:
    """끝 코드 -11 -> '신호 11 (SIGSEGV)'."""

    if code is not None and code < 0:
        try:
            name = signal.Signals(-code).name
        except ValueError:
            name = "?"
        return f"신호 {-code} ({name})"
    return f"끝 코드 {code}"


# PySide6 (Qt 6.5 부터) 의 xcb 플러그인은 libxcb-cursor.so.0 이 있어야 뜬다 - pip 으로는 못 넣는다.
XCB_CURSOR_HELP = (
    "    PySide6(Qt 6.5 이상)는 시스템 라이브러리 libxcb-cursor.so.0 이 있어야 창을 띄웁니다.",
    "    - 관리자에게 설치를 부탁하거나 (RHEL 8: xcb-util-cursor 패키지),",
    "    - 그 파일을 ~/.storage_manager_vwp/lib/ (또는 앱 폴더 lib/) 에 두면 run.csh 가 먼저 찾습니다.",
    "    - 그동안은 PyQt5 로: setenv STORAGE_MANAGER_QT pyqt5",
)


def _needs_xcb_cursor(display: dict) -> bool:
    if any("xcb-cursor" in str(name) for name in display.get("missing") or []):
        return True
    return "xcb-cursor" in (display.get("reason") or "")


def _main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Storage Manager VWP 진단")
    parser.add_argument("--data-dir")
    parser.add_argument("--python-only", action="store_true",
                        help="Python 버전/모듈과 띄울 화면 라이브러리(불러 보지는 않음)만 점검하고 종료")
    args = parser.parse_args()

    if args.python_only:
        python_result = check_python_version()
        modules_result = check_modules()
        ok = python_result["ok"] and all(item["ok"] for item in modules_result.values())
        print(format_report({
            "ok": ok,
            "python": python_result,
            "modules": modules_result,
            "pyqt5": {"skipped": True},
            "qt_choice": check_qt_choice(),
            "display": {"checked": False, "ok": True, "reason": None, "missing": []},
            "data_dir": {"configured": False, "ok": False, "path": None, "error": None},
        }))
        return 0 if ok else 1

    resolved = paths.resolve_data_dir(args.data_dir)
    result = run_diagnostics(resolved)
    print(format_report(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(_main())
