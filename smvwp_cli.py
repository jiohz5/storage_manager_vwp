#!/usr/bin/env python3
"""Storage Manager VWP 단일 진입점.

    ./smvwp_cli.py gui                     # 관리 GUI (run.csh가 호출)
    ./smvwp_cli.py collect                 # 15분 수집 한 번 (cron)
    ./smvwp_cli.py scan                    # 야간 상세 스캔 (cron, 22:00~06:00)
    ./smvwp_cli.py scan --now              # 시간창 무시하고 지금 실행
    ./smvwp_cli.py scan --stop             # 실행 중인 스캔에 안전 중지 요청
    ./smvwp_cli.py scan --now --parallel 4 # 볼륨 4개 동시 - 부하 실측용
    ./smvwp_cli.py scan --now --engine du # 예전 du 방식으로 한 번만
    ./smvwp_cli.py loadtest                # 부하 시험 - 세기마다 잠깐씩 걸어 보고 낮 · 밤 추천
    ./smvwp_cli.py loadtest --deep         # 깊은 시험 - 볼륨 x 스레드 격자를 두 번씩, 한계 찾기까지 (한 시간 남짓)
    ./smvwp_cli.py notify                  # 트레이 알림기 실행
    ./smvwp_cli.py notify --install-autostart

이전에는 하위 명령마다 별도 스크립트(app.py, collector_cli.py,
nightly_scan_cli.py, notifier_cli.py)를 뒀는데, 넷 다 "sys.path를 잡고 모듈을
호출한다"는 같은 껍데기였다. 폐쇄망에는 파일 하나하나가 반입 대상이므로 굳이
넷으로 나눠 둘 이유가 없어 하나로 합쳤다.

**화면 라이브러리(PyQt5 · PySide6, `smvwp.qt`)는 GUI/트레이 경로에서만 import한다.** cron이 부르는
`collect`와 `scan`은 화면이 없는 환경에서 돌아야 하므로, 모듈 최상단에서 Qt 를 건드리면
안 된다 (각 핸들러 안에서 늦게 import한다).
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# 어느 작업 디렉터리에서 호출되더라도 `smvwp` 패키지를 찾을 수 있게 한다.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from smvwp import config as config_module  # noqa: E402
from smvwp import paths  # noqa: E402

# 수집 이력·보고서·알림을 담기에 최소한 이 정도는 있어야 한다는 기준. 여유가
# 이보다 적으면 경고한다 (막지는 않는다 - 폐쇄망에서 선택지가 적을 수 있다).
MIN_RECOMMENDED_FREE_BYTES = 500 * 1024 * 1024  # 500MB

PYQT5_MISSING_MESSAGE = """\
ERROR: 화면 라이브러리({binding})를 불러올 수 없습니다 ({error}).

지금 쓰고 있는 Python은 다음입니다:

  {python}

이 앱의 화면은 PyQt5 또는 PySide6 를 씁니다 (추가 테마 패키지 없이 자체 QSS를 입힙니다).
고르는 값: STORAGE_MANAGER_QT={wanted} (auto 면 PySide6 먼저, 없거나 안 뜨면 PyQt5).
사내에 PyQt5나 PySide6가 들어 있는 Python이 따로 있다면 STORAGE_MANAGER_PYTHON_BIN을
그쪽 실행 파일로 다시 지정하세요.

전체 진단은 다음으로 볼 수 있습니다 (GUI 없이 동작합니다):

  ./run.csh --diagnose

GUI 없이 수집만 하려면 아래 하위 명령은 GUI 툴킷 없이도 동작합니다:

  ./smvwp_cli.py collect
  ./smvwp_cli.py load                    # 쌓인 서버 부하 이력 보기
  ./smvwp_cli.py status                  # 지금 제대로 돌고 있나
  ./smvwp_cli.py usage                   # 누가 이 도구를 얼마나 쓰는지
  ./smvwp_cli.py scan
"""

DATA_DIR_MISSING_MESSAGE = (
    "ERROR: 데이터 디렉터리를 찾을 수 없습니다. --data-dir을 지정하거나 "
    "STORAGE_MANAGER_DATA_DIR을 설정하거나, GUI를 한 번 실행해 위치를 저장하세요."
)


def _resolve_or_fail(explicit):
    """헤드리스 경로용 데이터 디렉터리 해석.

    cron은 대화형이 아니므로 물어볼 수 없다. 못 찾으면 조용히 기본값을 만들지
    않고 명확히 실패한다 - 엉뚱한 곳에 수집 이력이 쌓이는 것보다 낫다."""

    data_dir = paths.resolve_data_dir(explicit)
    if data_dir is None:
        print(DATA_DIR_MISSING_MESSAGE, file=sys.stderr)
        raise SystemExit(2)
    return data_dir


# -- gui -------------------------------------------------------------------

def _suggestion_text() -> str:
    """쓸 수 있는 후보와 여유 공간을 보여준다.

    폐쇄망에서 관리자가 아니면 데이터를 둘 곳이 몇 군데 없다. 빈 파일 선택창만
    띄우면 어디를 골라야 할지 알 수 없으므로, 확실히 사용자 것인 위치와 그
    여유 공간을 먼저 보여주고 판단하게 한다."""

    lines = []
    for info in paths.suggest_data_dirs():
        free = paths.format_bytes(info.free_bytes)
        state = "쓰기 가능" if info.usable else "쓰기 불가"
        lines.append(f"  {info.path}\n      여유 {free} · {state}")
    if not lines:
        return ""
    return "\n\n쓸 수 있을 만한 위치:\n" + "\n".join(lines)


def _prompt_for_data_dir_gui() -> Path:
    from smvwp.qt.QtWidgets import QApplication, QFileDialog, QMessageBox

    QApplication.instance() or QApplication(sys.argv)
    QMessageBox.information(
        None,
        "데이터 디렉터리 지정",
        "Storage Manager VWP를 처음 실행합니다.\n"
        "수집 데이터를 저장할, 모니터링 대상과는 분리된 쓰기 가능한 디렉터리를 선택하세요.\n"
        "모니터링 대상이 가득 차도 기록할 수 있도록 다른 파일시스템을 권장합니다."
        + _suggestion_text(),
    )
    selected = QFileDialog.getExistingDirectory(None, "데이터 디렉터리 선택")
    if not selected:
        QMessageBox.critical(None, "데이터 디렉터리 필요", "데이터 디렉터리를 선택하지 않아 종료합니다.")
        raise SystemExit(2)

    # 고른 곳의 여유 공간을 바로 확인해 준다 - 나중에 가득 차서 수집이 멈추는
    # 것보다 지금 아는 편이 낫다.
    info = paths.describe_location(Path(selected))
    if info.free_bytes is not None and info.free_bytes < MIN_RECOMMENDED_FREE_BYTES:
        QMessageBox.warning(
            None,
            "여유 공간 부족",
            f"선택한 위치의 여유 공간이 {paths.format_bytes(info.free_bytes)}뿐입니다.\n"
            f"권장 최소는 {paths.format_bytes(MIN_RECOMMENDED_FREE_BYTES)}입니다.\n"
            "공간이 부족하면 수집과 알림 기록이 멈출 수 있습니다.",
        )
    return Path(selected)


def _resolve_data_dir_interactive(explicit) -> Path:
    resolved = paths.resolve_data_dir(explicit)
    if resolved is not None:
        return resolved
    resolved = _prompt_for_data_dir_gui()
    try:
        paths.ensure_writable(resolved)
    except paths.DataDirError:
        # 쓸 수 없어도 설정이 있는 (남이 꾸린) 폴더면 보기 전용으로 본다 (`gui_start`).
        if not config_module.config_file(resolved).exists():
            raise
    paths.remember_data_dir(resolved)
    return resolved


@dataclass
class GuiStart:
    """`gui` 가 무엇으로 창을 띄울지."""

    config: object
    view_only: bool
    writable: bool
    # 창 기록(`applog`)·오류 보고(`feedback`)를 남길 곳 - 쓸 수 없거나 관리자가 아니면 내 홈.
    log_dir: Path
    # 관리자(`admin_user`)인가 - 아니면 쓸 수 있는 폴더라도 보기 전용 (2026-12-08).
    admin: bool = True
    user: str = ""


def _say_shares(data_dir: Path) -> None:
    """관리자가 띄울 때 - 남이 이 데이터 폴더를 못 여는 곳이 있으면 한 줄과 고칠 명령 (`share_access`).

    남(관리자가 아닌 사람)의 창은 보기 전용으로 이 폴더를 읽는다. 폴더가 744 면 남은 들어가지
    못해 창이 뜨지 않는다 (2026-12-16) - 남이 부딪히기 전에 관리자가 본다."""

    from smvwp import share_access

    try:
        found = share_access.others_problems(data_dir)
    except Exception:  # pragma: no cover - 점검이 띄우기를 막지 않는다
        return
    if not found.ok:
        print(f"공용 읽기: 다른 사용자가 {found.summary()} -> {found.fix()}")


def gui_start(args, data_dir: Path, home: Optional[Path] = None) -> GuiStart:
    """데이터 폴더를 정한 다음 - 설정, 보기 전용인가, 기록을 남길 곳 (Qt 없이 시험한다).

    데이터 폴더에 쓸 수 없으면 저절로 보기 전용이다. 예전에는 설정 읽기가 쓰기 권한부터 봐서
    창이 아예 뜨지 않았다 (2026-12-07 실기 - 권한을 777 로 풀어야 떴다). `--readonly` 와
    계정을 고른 창(`--accounts`·`--userset`, `smvwp.scope`)도 보기 전용이다. 관리자(`admin_users`,
    처음 값 jioh - `smvwp.admin_user`)가 아니면 쓸 수 있는 폴더라도 보기 전용이다. 보기 전용이면
    프로세스 전체가 설정과 사용 기록을 쓰지 않는다. 고른 것이 잘못되면 `scope.ScopeError`."""

    from smvwp import admin_user, scope, usage_log

    try:
        paths.ensure_writable(data_dir)
        writable = True
    except paths.DataDirError:
        writable = False
    user = admin_user.current_user()
    admins = admin_user.admins_in(data_dir)
    admin = admin_user.is_admin(admins, user)
    names = getattr(args, "accounts", None)
    userset = getattr(args, "userset", None)
    view_only = (bool(getattr(args, "view_only", False)) or not writable or not admin
                 or bool(names or userset))
    config_module.set_read_only(view_only)
    usage_log.set_enabled(not view_only)
    if not writable:
        print(f"데이터 폴더에 쓸 수 없어 보기 전용으로 띄웁니다: {data_dir}")
    elif not admin:
        print(f"관리자({admin_user.label(admins)})가 아닌 계정({user or '알 수 없음'})이라 "
              "보기 전용으로 띄웁니다")
    config = config_module.load_config(data_dir)
    if writable and admin:
        _say_shares(data_dir)
    chosen = scope.choose(config, data_dir, names=names, userset=userset, home=home)
    if chosen is not None:
        if chosen.unknown:
            print("맞는 계정이 없어 뺀 말: " + ", ".join(chosen.unknown))
        print(f"{chosen.label} - 계정 {len(chosen.accounts)}개만 보기 전용으로 띄웁니다")
        config = scope.narrow(config, chosen)
    return GuiStart(config=config, view_only=view_only, writable=writable,
                    log_dir=Path(data_dir) if writable and admin else paths.pointer_dir(home),
                    admin=admin, user=user)


def command_gui(args) -> int:
    """관리 GUI를 띄운다.

    화면 라이브러리가 없을 때 파이썬 스택트레이스만 뜨면 반입된 장비에서 원인을 짚기
    어렵다. GUI가 실제로 필요해지는 이 지점에서 친절히 안내한다."""

    # auto 가 PySide6 를 골랐고 PyQt5 도 있는데 이 장비에서 PySide6 창이 안 뜨면 PyQt5 로 (`qt.settle` -
    # 지금 auto 는 PyQt5 먼저라 할 일이 없다).
    # Qt 를 불러오기 전이어야 한다 (한 프로세스에 둘을 올리지 않는다).
    from smvwp import qt as qt_choice

    fell_back = qt_choice.settle()
    if fell_back:
        print(f"화면 라이브러리: PySide6 창이 이 장비에서 뜨지 않아 PyQt5 로 띄웁니다 ({fell_back})")
    try:
        from smvwp.qt.QtWidgets import QApplication, QMessageBox
    except ImportError as exc:
        from smvwp import qt

        print(
            PYQT5_MISSING_MESSAGE.format(error=exc, python=sys.executable,
                                         binding=qt.BINDING or "PyQt5 · PySide6", wanted=qt.wanted()),
            file=sys.stderr,
        )
        return 2

    # 창이 뜨기까지, 첫 데이터까지 걸린 시간과 화면이 멈춘 자리를 로그에 남긴다
    # (`smvwp.gui.stall_watch` - diagnose 가 모은다).
    from smvwp.gui import stall_watch

    stall_watch.started()
    app = QApplication(sys.argv)

    # 위젯을 만들기 전에 테마를 입힌다 - 나중에 적용하면 이미 만들어진
    # 위젯이 기본 외양으로 한 번 그려졌다가 바뀌어 깜빡인다.
    from smvwp.gui import theme

    # 어두운 화면을 골랐던 사람이면 처음부터 어둡게 - 밝게 그렸다가 바꾸면 깜빡인다.
    theme.apply(app, theme.saved_mode())

    from smvwp import scope

    try:
        data_dir = _resolve_data_dir_interactive(args.data_dir)
        start = gui_start(args, data_dir)
    except (paths.DataDirError, config_module.ConfigError, scope.ScopeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        QMessageBox.critical(None, "시작 실패", str(exc))
        return 1

    # 창의 오류는 데이터 디렉터리의 logs/ 에 남긴다 (`smvwp.applog` 참고) - 쓸 수 없으면 내 홈.
    from smvwp import applog

    applog.log_to_file(applog.gui_log_path(start.log_dir))
    applog.keep_running_on_errors()
    # 오류 보고 - 경고·오류를 [SM 코드] 줄로 logs/feedback-<호스트>.log 에 쌓고 옆 메뉴
    # '진단' 아래에 센다. 터미널 피드백 코드를 꺼 둔 사람(setenv SMVWP_FEEDBACK 0)도.
    from smvwp import feedback

    feedback.attach_log(feedback.log_path(start.log_dir))
    # 세그폴트처럼 Qt 안에서 통째로 죽으면 아무것도 안 남았다 (2026-12-16 실기 '진단') - 그때
    # 모든 스레드의 스택을 logs/crash-<호스트>.log 에. 지난번 것이 있으면 경고 한 줄로 알린다.
    from smvwp import __version__

    applog.catch_crashes(start.log_dir, version=__version__)
    if fell_back:
        # 오류 보고에도 센다 - 그 장비는 PySide6 를 쓰려면 손볼 것이 있다 (libxcb-cursor 등)
        import logging

        logging.getLogger("smvwp.qt").warning("PySide6 창이 뜨지 않아 PyQt5 로 띄웠습니다: %s", fell_back)

    from smvwp.gui.main_window import MainWindow

    window = MainWindow(data_dir, start.config, view_only=start.view_only)
    window.show()
    stall_watch.mark("창이 뜰 때")
    watch = stall_watch.StallWatch().start(window)
    # 창이 뜬 뒤에 안내를 띄운다 - 부모 창 없이 모달이 먼저 뜨는 것을 피한다.
    window.show_first_run_if_needed()
    try:
        return app.exec()
    finally:
        watch.stop()


def command_usersets(args) -> int:
    """계정 세트 (`usersets.conf`) - 찾는 곳, 세트마다 맞는 계정. 읽기만 한다."""

    from smvwp import scope

    data_dir = _resolve_or_fail(args.data_dir)
    try:
        config = config_module.load_config(data_dir, read_only=True)
    except config_module.ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for line in scope.listing(config, data_dir):
        print(line)
    return 0


def command_collect(args) -> int:
    from smvwp.cycle import run_collection_cycle

    data_dir = _resolve_or_fail(args.data_dir)
    try:
        config = config_module.load_config(data_dir)
    except config_module.ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    try:
        records = run_collection_cycle(data_dir, config)
    finally:
        _revive_night_scan(data_dir, config)
    failed = [r for r in records if not r.ok]
    print(f"수집 완료: {len(records)}개 계정, 실패 {len(failed)}건")
    for record in failed:
        print(f"  - {record.account_id}: {record.error_message}")
    return 0


def _revive_night_scan(data_dir, config) -> None:
    """끝을 못 내고 사라진 밤 스캔을 다시 띄운다 (`revive`) - 못 봐도 수집은 그대로, 다음 수집이 다시 본다."""

    from smvwp import revive

    try:
        said = revive.check(data_dir, config.settings)
    except Exception as exc:  # noqa: BLE001
        print(f"밤 스캔이 끊겼는지 보지 못했습니다 - 다음 수집이 다시 봅니다: {type(exc).__name__}: {exc}", file=sys.stderr)
        return
    if said:
        print(said)


# -- cron ------------------------------------------------------------------


def command_cron(args) -> int:
    """cron 걸기 · 내리기 · 보기 (`setup_cron.csh` 가 부른다, `smvwp.cron_setup`).

    지금 crontab 의 우리 줄, 지금 돌고 있는 수집 · 상세 스캔, 줄마다 무엇이 무엇으로 바뀌는지,
    돌고 있는 것을 어떻게 하는지를 보이고 **묻지 않고 끝까지** 간다 (2026-12-09 "멈추게 하고
    재기동까지 한 번에, 선택권 없이"): 새 줄 쓰기 -> cron 이 띄운 · 옛 판 상세 스캔에 안전 중지
    -> 멈출 때까지 기다리기 -> 준비(`prepare`) -> 멈춘 스캔을 새 판으로 다시 띄우기. 걸기는
    관리자만 (`admin_gate`)."""

    import os
    import socket
    from datetime import datetime, timezone

    import smvwp
    from smvwp import admin_user, cron_setup, formatting, scan_lock

    if getattr(args, "finish_from", None):
        return _cron_behind(args)
    action = "remove" if args.remove else "show" if args.show else "install"
    data_dir = paths.resolve_data_dir(args.data_dir)
    if action == "install" and data_dir is None:
        print(DATA_DIR_MISSING_MESSAGE, file=sys.stderr)
        return 2
    app_dir = str(Path(__file__).resolve().parent)
    python_bin = os.environ.get("STORAGE_MANAGER_PYTHON_BIN") or sys.executable
    user = admin_user.current_user()
    admins = admin_user.admins_in(data_dir) if data_dir else admin_user.parse(admin_user.DEFAULT_ADMINS)
    admin = admin_user.is_admin(admins, user)

    crontab = cron_setup.read_crontab()
    desired = (cron_setup.desired_lines(python_bin, app_dir, str(data_dir), args.collector_only)
               if action == "install" else {})
    lock = earlier = None
    if data_dir is not None and scan_lock.is_locked(data_dir):
        lock = scan_lock.read_lock(data_dir)
    elif data_dir is not None:
        # 아무것도 안 도는데 지난 setup_cron 의 중지 요청이 남았으면 그 스캔은 다시 뜨지 못했다.
        earlier = scan_lock.read_stop_request(data_dir)
    plan = cron_setup.make_plan(
        action, crontab, desired, cron_setup.running_processes(), lock_info=lock,
        version=smvwp.__version__, app_dir=app_dir, code_mtime=cron_setup.code_time(Path(app_dir)),
        can_stop=admin and data_dir is not None, stopped_earlier=earlier)

    title = {"install": "cron 걸기", "remove": "cron 내리기", "show": "cron 보기"}[action]
    if action == "install" and args.collector_only:
        title += " (15분 수집만 - 밤은 창이 지킴)"
    head = [
        f"== {title} ==",
        f"  계정 {user or '?'} ({'관리자' if admin else '관리자 아님 - 관리자: ' + admin_user.label(admins)})"
        f" · 장비 {socket.gethostname().split('.')[0]} · 판 {smvwp.__version__}",
        f"  앱 폴더     {app_dir}",
        f"  데이터 폴더 {data_dir or '모름'}",
    ]
    if action == "install":
        head.append(f"  파이썬      {python_bin}")
    behind_now = cron_setup.running_behind(data_dir) if data_dir is not None else None
    if behind_now is not None:
        head.append(f"  뒤에서      setup_cron 이 뒤에서 이어 하는 중 - PID {behind_now['pid']} · "
                    f"{cron_setup._ago(behind_now['seconds'])} · 로그 {behind_now.get('log', '')}")
    scan_age = scan_started = None
    if lock is not None:
        try:
            began = datetime.fromisoformat(lock.started_at)
            scan_age = (datetime.now(timezone.utc) - began).total_seconds()
            scan_started = formatting.local_minute_text(lock.started_at)
        except (TypeError, ValueError):
            pass
    for line in cron_setup.render(plan, head, scan_age=scan_age, scan_started=scan_started or ""):
        print(line)
    print("")

    if action == "show":
        return 0
    if not crontab.ok:
        print(f"ERROR: 지금 crontab 을 읽지 못해 바꾸지 않습니다 (남의 줄을 지우게 됩니다): {crontab.error}",
              file=sys.stderr)
        return 1
    if action == "remove" and not plan.has_work:
        print("바꿀 것이 없습니다 - 이 도구의 줄이 없고 돌고 있는 상세 스캔도 없습니다.")
        return 0
    # 묻지 않는다 (2026-12-09) - 걸기는 관리자만 하므로(`admin_gate`) 그 사람이 돌린 것이 곧
    # 뜻이다. `--yes` 는 예전 스크립트가 붙여 부르므로 받기만 한다.
    pad = cron_setup.pad
    print(f"== {'내리는' if action == 'remove' else '거는'} 중 ==")
    if plan.changes_crontab:
        if action == "install":
            (Path(data_dir) / "logs").mkdir(parents=True, exist_ok=True)
        try:
            cron_setup.write_crontab(cron_setup.new_crontab(crontab, desired))
        except cron_setup.CronSetupError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print(f"  {pad('crontab')}{'우리 줄을 내렸습니다' if action == 'remove' else '새 줄을 걸었습니다'}")
    else:
        print(f"  {pad('crontab')}그대로 - 이미 이대로 걸려 있습니다")
    if plan.stop_scan:
        scan_lock.request_stop(data_dir, lock.run_id, by=cron_setup.SETUP_CRON_BY)
        print(f"  {pad('상세 스캔')}안전 중지를 요청했습니다 (run {lock.run_id[:8]})")

    restarted = behind = None
    if action == "install":
        if not args.wait:
            behind = _cron_hand_over(plan, lock, data_dir, desired, python_bin, app_dir)
        if behind is None:
            restarted = _cron_stop_prepare_restart(args, plan, lock, data_dir, desired, python_bin, app_dir)

    print("")
    print("== 끝 ==")
    after = cron_setup.read_crontab()
    for key in cron_setup.KEYS:
        lines = after.ours(key)
        print(f"  {pad(cron_setup.NAMES[key])}{cron_setup.state_text(lines)}")
    if restarted:
        print(f"  {pad('상세 스캔')}{restarted}")
    if behind is not None:
        print(f"  {pad('뒤에서')}멈추기 기다림 · 준비 · 다시 띄우기 - PID {behind} (터미널을 닫아도 돕니다)")
        print(f"  {pad('')}보기: tail -f {cron_setup.behind_log(data_dir)}")
        print("  이제 창을 열어도 됩니다: ./run.csh   (여기서 끝까지 보려면 ./setup_cron.csh --wait)")
    if plan.stop_scan or restarted:
        print(f"  상태 보기: {python_bin} {app_dir}/smvwp_cli.py scan --status")
    if action == "remove":
        print("  업데이트가 끝나면 다시 거세요: ./setup_cron.csh")
    return 0


def _cron_hand_over(plan, lock, data_dir, desired, python_bin, app_dir) -> Optional[int]:
    """멈추기 기다림 · 준비 · 다시 띄우기를 뒤로 넘긴다 (2026-12-13) - 넘긴 프로세스의 PID, 못 넘기면 None.

    사용자: "setup_cron.csh 를 돌리면 15분 넘게 기다려 run.csh 실행하는 걸 잊을 정도". 넘긴 것은 새
    세션이라 터미널을 닫아도 돌고 `logs/setup_cron.log` 에 남긴다 (`_cron_behind`)."""

    from smvwp import cron_setup

    pad = cron_setup.pad
    earlier = cron_setup.running_behind(data_dir)
    if earlier is not None:
        print(f"  {pad('뒤에서')}앞서 돌린 setup_cron 이 아직 이어 하는 중입니다 (PID {earlier['pid']}) - "
              f"이번 것은 그것이 끝난 뒤에 이어 합니다")
    state = None
    try:
        (Path(data_dir) / "logs").mkdir(parents=True, exist_ok=True)
        state = cron_setup.save_handover(data_dir, lock, plan.stop_scan, plan.resume_run, desired,
                                         python_bin, app_dir)
        proc = cron_setup.launch(cron_setup.behind_command(python_bin, app_dir, str(data_dir), state))
    except OSError as exc:
        if state is not None:
            try:
                state.unlink()
            except OSError:
                pass
        print(f"  {pad('뒤에서')}넘기지 못했습니다 ({exc}) - 여기서 끝까지 합니다")
        return None
    print(f"  {pad('뒤에서')}이어 합니다 - PID {proc.pid}, 새 세션 · 로그 {cron_setup.behind_log(data_dir)}")
    return proc.pid


def _cron_behind(args) -> int:
    """`setup_cron` 이 뒤로 넘긴 것 (`cron --finish-from`) - 멈추기 기다림 · 준비 · 다시 띄우기.

    출력은 `logs/setup_cron.log` 로 간다 - 줄마다 바로 (`tail -f` 로 따라 볼 수 있게). 앞서 넘긴
    것이 아직 돌면 끝나기를 기다린다 (`cron_setup.wait_turn`)."""

    import os
    from datetime import datetime
    from types import SimpleNamespace

    import smvwp
    from smvwp import cron_setup

    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(line_buffering=True)
        except (ValueError, OSError):
            pass
    started = time.monotonic()
    state_path = Path(args.finish_from)
    print("")
    print(f"== setup_cron 뒤에서 이어 하기 - {datetime.now():%Y-%m-%d %H:%M:%S} · 판 {smvwp.__version__}"
          f" · PID {os.getpid()} ==")
    try:
        state = cron_setup.load_handover(state_path)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"ERROR: 넘겨받은 것을 읽지 못했습니다 ({state_path}: {exc})")
        return 1
    data_dir = Path(state["data_dir"])
    if not cron_setup.wait_turn(data_dir, os.getpid()):
        print(f"  {cron_setup.pad('')}앞의 것이 {cron_setup.BEHIND_TURN_WAIT_SECONDS // 60}분 넘게 돌아 "
              f"그냥 이어 갑니다")
    cron_setup.mark_behind(data_dir, os.getpid())
    restarted = ""
    try:
        plan = SimpleNamespace(stop_scan=state["stop_scan"], resume_run=state["resume_run"])
        restarted = _cron_stop_prepare_restart(args, plan, state["holder"], data_dir, state["desired"],
                                               state["python_bin"], state["app_dir"])
    finally:
        cron_setup.clear_behind(data_dir, os.getpid())
        try:
            state_path.unlink()
        except OSError:
            pass
    print(f"== 끝 ({(time.monotonic() - started) / 60:.1f}분){' - ' + restarted if restarted else ''} ==")
    return 0


def _cron_stop_prepare_restart(args, plan, lock, data_dir, desired, python_bin, app_dir) -> str:
    """`cron` 걸기의 뒤쪽 - 멈추기를 기다리고, 준비하고, 멈춘 스캔을 새 판으로 다시 띄운다.

    끝 줄에 보탤 말 (다시 띄웠으면 무엇을, 아니면 빈 글)."""

    import logging
    from types import SimpleNamespace

    import smvwp
    from smvwp import cron_setup, scan_lock

    pad = cron_setup.pad
    outcome = cron_setup.FREE
    if plan.stop_scan:
        print(f"  {pad('')}걷던 폴더를 접고 마무리까지 끝내기를 기다립니다 "
              f"(최대 {cron_setup.STOP_WAIT_SECONDS // 60}분 - Ctrl+C 는 기다림만 그만)")
        outcome = cron_setup.wait_for_stop(data_dir, lock, smvwp.__version__, app_dir)
        print(f"  {pad('')}" + {
            cron_setup.FREE: "멈췄습니다",
            cron_setup.TAKEN: "멈췄고, 이 판의 다른 실행이 이어 돌고 있습니다 - 다시 띄우지 않습니다",
            cron_setup.TIMEOUT: "아직 멈추는 중 - 다시 띄운 스캔이 잠금이 빌 때까지 기다렸다가 이어받습니다",
            cron_setup.INTERRUPTED: "기다림을 그만뒀습니다 - 다시 띄운 스캔이 잠금이 빌 때까지 기다렸다가 "
                                    "이어받습니다",
        }[outcome])

    # 업데이트 뒤 준비 - 잠금이 비어 있을 때만 (돌고 있는 스캔과 겹치지 않게). 못 하면 다음
    # 스캔 · 수집이 DB 를 맞추므로 넘어간다. **무엇이 터져도 다시 띄우기까지 간다** (2026-12-09
    # 실기: 준비의 "database is locked" 가 명령을 끝내 멈춘 스캔이 다시 뜨지 않았다).
    if scan_lock.is_locked(data_dir):
        print(f"  {pad('준비')}건너뜀 - 상세 스캔이 돌고 있습니다 (DB 는 다음 스캔 · 수집이 맞춥니다)")
    elif (plan.stop_scan and outcome == cron_setup.TIMEOUT and lock is not None
          and cron_setup.still_finishing(lock)):
        # 2026-12-11 실기 - 15분 뒤 잠금은 비었지만 멈춘 스캔이 아직 마무리(헬스체크 대조 · 보고서) 중이었다.
        # 준비가 같은 일을 나란히 해 'DB 맞추기 132.9초 · 헬스체크 430초' - 둘이 서로의 잠금을 기다렸다.
        print(f"  {pad('준비')}건너뜀 - 멈춘 스캔이 아직 마무리(요약 · 헬스체크 · 보고서) 중입니다 "
              f"(PID {lock.pid}) - 같은 것을 나란히 쓰면 서로 기다립니다. DB 는 그 마무리와 다음 수집이 맞춥니다")
    else:
        print(f"  {pad('준비')}prepare")
        try:
            code = command_prepare(SimpleNamespace(data_dir=str(data_dir), inside_cron=True))
        except Exception as exc:  # noqa: BLE001 - 준비는 덤이다, 다시 띄우기가 먼저
            logging.getLogger("smvwp_cli").exception("setup_cron 의 준비가 끝까지 못 감")
            print(f"  {pad('')}준비 중 오류 ({type(exc).__name__}: {exc}) - 이어서 갑니다")
        else:
            if code != 0:
                print(f"  {pad('')}준비가 끝 코드 {code} 로 끝났습니다 - 위 줄을 보세요. 이어서 갑니다")

    if plan.resume_run:
        print(f"  {pad('다시 띄우기')}지난 setup_cron 이 멈춘 스캔(run {plan.resume_run[:8]})을 이어서")
    elif not plan.stop_scan or outcome == cron_setup.TAKEN:
        return ""
    try:
        settings = config_module.load_config(data_dir).settings
    except config_module.ConfigError:
        settings = config_module.Settings()
    night = cron_setup.in_night_window(settings)
    key = cron_setup.restart_key(desired, night, bool(getattr(settings, "daytime_scan", False)))
    if not key:
        why = ("스캔 줄을 걸지 않았습니다 (--collector-only)" if not desired.get("nightly")
               else "낮이고 낮 스캔이 꺼져 있습니다 (설정 daytime_scan) - 밤 줄 22:00 에 이어 잽니다")
        print(f"  {pad('다시 띄우기')}안 함 - {why}")
        return ""
    wait = (cron_setup.RESTART_WAIT_SECONDS if outcome == cron_setup.FREE
            else cron_setup.RESTART_LONG_WAIT_SECONDS)
    command = cron_setup.job_command(key, python_bin, app_dir, str(data_dir), cron_setup.nice_prefix(),
                                     wait_lock=wait)
    log = f"{data_dir}/logs/{cron_setup.LOGS[key]}"
    try:
        proc = cron_setup.launch(command)
    except OSError as exc:
        print(f"  {pad('다시 띄우기')}못 했습니다 ({exc}) - {cron_setup.NAMES[key]} 줄이 다음 때에 잽니다")
        return ""
    print(f"  {pad('다시 띄우기')}{cron_setup.NAMES[key]} - PID {proc.pid}, 새 세션 (창을 닫아도 돕니다)")
    print(f"  {pad('')}로그 {log}")
    old_run = lock.run_id if lock is not None else plan.resume_run
    state, detail = cron_setup.confirm_start(data_dir, proc, old_run, smvwp.__version__)
    if state == cron_setup.STARTED:
        said = f"돌기 시작했습니다 (run {detail.run_id[:8]}, 판 {detail.version})"
    elif state == cron_setup.ENDED:
        said = f"곧 끝났습니다 (끝 코드 {detail}) - 로그의 끝 줄에 까닭이 있습니다"
    else:
        said = f"잠금이 비기를 기다리는 중 (최대 {wait // 60}분) - 비면 이어 잽니다"
    print(f"  {pad('')}{said}")
    return f"{cron_setup.NAMES[key]} 다시 띄움 - {said}"


# -- prepare ---------------------------------------------------------------


def _write_scan_view(data_dir, config) -> str:
    from smvwp import night_view, scan_view

    night_view.write_quietly(data_dir)
    return str(scan_view.write(data_dir, config))


def _snapshot_note(done) -> str:
    """`prepare` 한 줄 - 스냅샷 폴더의 옛 기록을 걷어낸 계정과 폴더."""

    if not done:
        return "없음"
    parts = [f"{name}({', '.join(result['dirs'])}) {result['rows']}줄" for name, result in done.items()]
    return f"{len(done)}개 계정 - " + " · ".join(parts)


def command_prepare(args) -> int:
    """업데이트 뒤 한 번 - DB 를 새 판에 맞추고, 창이 읽을 것을 미리 남긴다.

    새 판이 인덱스나 표를 보태면 DB 를 처음 여는 프로세스가 그것을 만든다. 창이 그
    첫 프로세스가 되면 홈이 그동안 기다리고(실기: 115초), 그사이 다른 수집은 "스캔 DB
    가 잠겨" 를 만난다. cron 을 내리고 창을 닫은 채 이것을 한 번 돌리면 아무도
    기다리지 않는다. 헬스체크 대조와 스캔 탭 요약도 여기서 남긴다 - 안 그러면 다음
    야간 스캔까지 창이 열 때마다 스스로 읽는다."""

    from smvwp import health, nightly_scan, scan_lock, scan_store, store

    data_dir = _resolve_or_fail(args.data_dir)
    try:
        config = config_module.load_config(data_dir)
    except config_module.ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if scan_lock.is_locked(data_dir):
        print("상세 스캔이 돌고 있습니다 - 끝난 뒤(또는 smvwp_cli.py scan --stop 뒤) 다시 돌리세요.",
              file=sys.stderr)
        return 1

    def opened(module):
        with module.session(data_dir):
            pass

    steps = [
        ("표본 DB 맞추기", lambda: opened(store)),
        ("스캔 DB 맞추기", lambda: opened(scan_store)),
    ]
    steps += [
        # 예전 규칙(이름이 꼭 `.snapshot`)으로 잰 계정 바로 아래 스냅샷 폴더 - 대조 · 요약을
        # 남기기 전에 (둘 다 결과 표를 읽는다).
        ("스냅샷 기록 걷어내기", lambda: _snapshot_note(nightly_scan.drop_snapshot_records(data_dir, config))),
        ("헬스체크 대조 남기기", lambda: _health_note(health.save_results(data_dir, config))),
        ("스캔 탭 요약 남기기", lambda: f"{nightly_scan.save_summaries(data_dir, config)}개 계정 새로"),
        ("한 바퀴 시작 남기기", lambda: nightly_scan.advance_pass(data_dir, config) and "남김"),
        # 창은 상세 스캔 상태를 이 파일에서 읽는다 (`scan_view`) - 다음 수집 전에도.
        ("상세 스캔 결과 파일 쓰기", lambda: _write_scan_view(data_dir, config)),
        # 야간 스캔은 마지막 스캔 뒤로 많이 변한 계정을 먼저 돈다 (`scan_order`). 이 규칙
        # 전에 끝난 스캔에는 그때의 사용량이 없어, 표본 이력에서 찾아 채운다.
        ("스캔 때의 사용량 채우기",
         lambda: f"{nightly_scan.backfill_scan_usage(data_dir, config)}개 계정"),
        # '최근 늘어난 곳' 은 바퀴 끝마다 쌓는데, 업데이트 전 기록(결과 표의 두 바퀴 · 폴더 이력)으로
        # 미리 - 다음 스캔까지 비어 있지 않게 (2026-12-16).
        ("최근 늘어난 곳 채우기", lambda: f"{nightly_scan.fill_recent(data_dir, config)}줄"),
        # '과제 이력' 도 다음 바퀴를 기다리지 않게 - 지금 있는 run 들로 대장을 시작한다 (2027-01-02).
        ("run 대장 시작하기", lambda: f"{nightly_scan.fill_ledgers(data_dir, config)}개 계정"),
        # 서버 부하 창은 지난 날의 작업 · 마운트 요약을 이 묶음에서 읽는다 - 수집기도 15분마다
        # 조금씩 하지만, 업데이트 뒤 밀린 날(최대 90일)을 한 번에.
        ("서버 부하 날마다 묶기", lambda: f"{_roll_server_days(data_dir)}일"),
    ]

    # `setup_cron.csh` 가 부를 때(`inside_cron`)는 그 흐름 안의 한 단계 - 머리 · 끝 안내를 줄인다.
    inside = bool(getattr(args, "inside_cron", False))
    if not inside:
        print(f"업데이트 뒤 준비 - {data_dir}")
        print("(cron 을 내리고 창을 모두 닫은 채 돌립니다. 처음 한 번은 표가 크면 오래 걸립니다.)")
    lead = "    " if inside else "  "
    total = time.monotonic()
    budget = {"tries": PREPARE_BUSY_RETRIES}
    skipped = 0
    for label, work in steps:
        started = time.monotonic()
        note, problem = _prepare_step(label, work, budget)
        took = f"{lead}{label:<14} {time.monotonic() - started:7.1f}초"
        if problem:
            skipped += 1
            print(f"{took}  건너뜀 - {problem}")
        else:
            print(took + (f"  {note}" if note else ""))
    left = f" - 건너뛴 단계 {skipped}개 (다음 스캔 · 수집이 채웁니다, 다시 돌려도 됩니다)" if skipped else ""
    if inside:
        print(f"{lead}준비 끝 ({time.monotonic() - total:.1f}초){left}")
    else:
        print(f"끝 ({time.monotonic() - total:.1f}초){left}. 이제 cron 을 다시 올립니다: ./setup_cron.csh")
    return 1 if skipped else 0


# 준비 단계가 스캔 DB 잠김을 만나면 쉬었다 다시 하는 횟수 (모든 단계를 합쳐서 - 잠김이 이어지면
# 단계마다 오래 기다리지 않게) 와 쉬는 시간. 연결 자체도 `sqlite_db.CONNECT_TIMEOUT_SECONDS` 기다린다.
PREPARE_BUSY_RETRIES = 3
PREPARE_BUSY_WAIT_SECONDS = 15.0


def _health_note(saved) -> str:
    """`health.save_results` 의 답을 한 줄로 - 입력이 그대로인 계정은 다시 대조하지 않는다."""

    return f"{saved.total}개 프로젝트 계정 · 다시 대조 {saved.compared}개"


def _prepare_step(label, work, budget):
    """준비 한 단계 - `(알릴 말, 건너뛴 까닭)`. 건너뛰지 않았으면 까닭은 빈 글.

    2026-12-09 실기 `[SM E-J8MG2-DXHK6-01J2N-OE]` - '스캔 탭 요약 남기기' 의 commit 이 "database is
    locked" 로 터져 `prepare`(와 그것을 부른 setup_cron)가 통째로 끝났다. 이제 잠김은 쉬었다 다시
    하고, 그래도면 그 단계만 건너뛴다. 다른 오류도 로그에 남기고 그 단계만 건너뛴다 - 단계마다
    다음 스캔 · 수집이 다시 하는 일이다."""

    import logging

    from smvwp import sqlite_db

    log = logging.getLogger("smvwp_cli")
    while True:
        try:
            return work(), ""
        except Exception as exc:  # noqa: BLE001 - 단계 하나 때문에 나머지를 버리지 않는다
            if sqlite_db.is_busy(exc):
                if budget["tries"] > 0:
                    budget["tries"] -= 1
                    time.sleep(PREPARE_BUSY_WAIT_SECONDS)
                    continue
                log.warning("준비 '%s' 건너뜀 - 스캔 DB 가 잠겨 있음 (%s)", label, exc)
                return "", "스캔 DB 가 잠겨 있습니다 (다른 프로세스가 쓰는 중)"
            log.exception("준비 '%s' 실패", label)
            return "", f"오류 {type(exc).__name__}: {exc}"


def _roll_server_days(data_dir) -> int:
    from smvwp import scan_store

    with scan_store.session(data_dir) as conn:
        return scan_store.server_days.roll_days(conn)


# -- load ------------------------------------------------------------------
#
# 이 명령이 답하려는 것: **낮에 돌려도 되나, 몇 갈래까지 되나, 그때 누가 서버를
# 쓰고 있었나.** 표본을 아무리 쌓아도 꺼내 볼 길이 없으면 판단에 못 쓴다.


def _bar(value, full=100.0, width=20) -> str:
    """숫자 하나를 눈으로 견줄 수 있게. 값이 없으면 빈 칸."""

    if value is None:
        return " " * width
    filled = int(round(min(1.0, max(0.0, value / full)) * width))
    return "#" * filled + "." * (width - filled)


def _num(value, digits=1, suffix="") -> str:
    return "-" if value is None else f"{value:,.{digits}f}{suffix}"


def command_export(args) -> int:
    """스캔 결과를 CSV · JSON 으로 - 창이 읽는 것과 같은 스냅샷이라 저장소를 건드리지 않는다."""

    from smvwp import export, run_ledger, scan_view

    data_dir = _resolve_or_fail(args.data_dir)
    snapshot = scan_view.load(data_dir, config_module.load_config(data_dir))
    if args.what == "history":
        for entry in snapshot.accounts:
            try:
                entry.ledger = run_ledger.view(run_ledger.load(data_dir, entry.account_id))
            except (OSError, ValueError) as exc:
                print(f"{entry.account_name}: 과제 이력을 읽지 못했습니다 - {exc}", file=sys.stderr)
    try:
        columns, rows = export.rows_of(args.what, snapshot, args.account or ())
    except export.UnknownAccount as exc:
        print(f"ERROR: 그런 계정이 없습니다: {exc}", file=sys.stderr)
        return 1
    text = export.text_of(columns, rows, args.format)
    if not args.out:
        sys.stdout.write(text)
        return 0
    try:
        # 남의 파일을 덮어쓰지 않는다 ("x"). 엑셀은 BOM 이 있어야 한글을 읽는다.
        with open(args.out, "x", encoding="utf-8-sig" if args.format == "csv" else "utf-8", newline="") as handle:
            handle.write(text)
    except FileExistsError:
        print(f"ERROR: 이미 있는 파일입니다 (덮어쓰지 않습니다): {args.out}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"ERROR: {args.out} 에 쓸 수 없습니다: {exc.strerror or exc}", file=sys.stderr)
        return 1
    print(f"{len(rows):,}줄: {args.out}")
    return 0


def command_load(args) -> int:
    from smvwp import formatting, loadreport, scan_store
    from smvwp.reports import pad

    data_dir = _resolve_or_fail(args.data_dir)
    since = loadreport.range_start(args.days)

    with scan_store.session(data_dir) as conn:
        # 창과 같은 길 - 지난 날은 날마다 묶어 둔 것에서 (`server_days`).
        profile = scan_store.server_days.profile(conn, since)
        if not profile.samples:
            print("아직 서버 부하 표본이 없습니다.")
            print("수집기(15분 주기)가 한 번은 돌아야 쌓이기 시작합니다:")
            print("  ./smvwp_cli.py collect")
            return 0

        print(f"== 서버 부하 최근 {args.days}일 ==  표본 {profile.samples:,}벌")
        print()

        # -- 스캔이 돌 때와 안 돌 때 --------------------------------------
        #
        # "스캔이 서버를 얼마나 흔드나"에 답하는 가장 곧은 방법 - 같은 서버의
        # 두 상태를 나란히 놓는 것.
        split = profile.split
        print("[스캔 중 vs 평소]  (CPU 는 우리를 뺀 나머지 기준)")
        print(
            pad("", 12) + pad("표본", 8, ">") + pad("CPU평균", 10, ">")
            + pad("CPU최고", 10, ">") + pad("load", 8, ">")
            + pad("대기중", 9, ">") + pad("NFS ops/s", 12, ">")
        )
        for key in ("without_scan", "with_scan"):
            bucket = split[key]
            print(
                pad(bucket.label, 12)
                + pad(f"{bucket.samples:,}", 8, ">")
                + pad(_num(bucket.others_cpu.average, 1, "%"), 10, ">")
                + pad(_num(bucket.others_cpu.peak, 1, "%"), 10, ">")
                + pad(_num(bucket.load_avg.average), 8, ">")
                + pad(_num(bucket.blocked_others.average), 9, ">")
                + pad(_num(bucket.nfs_ops.average, 0), 12, ">")
            )
        print()

        # -- 날짜별 (창의 첫 쪽과 같은 셈) -------------------------------------
        print("[날짜별]  장비 전체 CPU 가운데 (코어 전부 = 100%)")
        for day in reversed(profile.days):
            if not day.hours:
                print("  " + pad(formatting.day_text(day.day), 12) + "표본 없음")
                continue
            scan = (f"우리 스캔 {day.scan_seconds / 3600:.1f}시간 · 도는 동안 {_num(day.scan_cpu(), 1, '%')}"
                    if day.scan_seconds else "우리 스캔 안 돎")
            average, hour, peak = day.others()
            others = ("다른 작업 못 잼" if average is None else
                      f"다른 작업 평균 {_num(average, 1, '%')} · 가장 바쁜 때 {hour:02d}시 {_num(peak, 1, '%')}")
            print("  " + pad(formatting.day_text(day.day), 12) + pad(scan, 38) + others)
        print()

        # -- 시간대별 --------------------------------------------------------
        buckets = profile.hours
        # 우리 몫을 함께 적지 않으면 "새벽은 한가하다"를 그대로 믿게 되는데, 사실은
        # 그 한가함 안에 우리가 들어 있다.
        print("[시간대별]  장비 전체 CPU 가운데 - 날마다 같은 무게로 평균, 우리 스캔은 도는 동안")
        print("  " + pad("", 28) + pad("다른 작업", 10, ">") + pad("우리 스캔", 11, ">") + pad("표본", 8, ">"))
        for bucket in buckets:
            print(
                "  " + pad(bucket.label, 6)
                + _bar(bucket.others_cpu.average) + "  "
                + pad(_num(bucket.others_cpu.average, 1, "%"), 10, ">")
                + pad(_num(bucket.ours_cpu.average, 1, "%"), 11, ">")
                + pad(f"{bucket.samples:,}", 8, ">")
            )
        print()

        # 우리 스캔이 돌던 시간대는 후보에서 뺀다 - 새벽이 한가한 것은 이미
        # 우리가 그 자리를 쓰고 있어서라, "여기에 더 얹으세요"가 되지 않는다.
        #
        # 제목을 "여유가 있는 시간대"라고 달지 않는다. 가장 한가한 축에 든
        # 시간대라도 여유가 없을 수 있는데, 그러면 제목이 약속한 것과 아래
        # 줄들이 서로 어긋난다. 순위는 순위대로 보여 주고 판단은 줄마다 붙인다.
        quiet = loadreport.quietest_hours(profile.idle_hours, limit=3)
        print("[다른 작업이 가장 적었던 시간대]  (우리 스캔이 없던 때만)")
        if not quiet:
            print("  아직 판단할 만큼 쌓이지 않았습니다.")
            print("  수집기가 며칠 더 돌아야 시간대별 표본이 모입니다.")
        else:
            for bucket in quiet:
                verdict = loadreport.daytime_verdict(bucket)
                mark = "여유 있음" if verdict.room else "여유 없음"
                print(
                    f"  {verdict.label}  {mark} - {verdict.reason}"
                    f"  (다른 작업 CPU {_num(verdict.others_cpu, 1, '%')},"
                    f" 표본 {verdict.samples})"
                )
            if not any(loadreport.daytime_verdict(item).room for item in quiet):
                print()
                print("  가장 한가한 시간대에도 여유가 없습니다 - 낮 스캔은 권하지 않습니다.")
        print()

        # -- 그때 무엇이 돌았나 ----------------------------------------------
        by = scan_store.BUSIEST_BY_MEMORY if args.by == "mem" else scan_store.BUSIEST_BY_CPU
        busiest, _ours = scan_store.server_days.jobs(conn, since, by=by, limit=args.limit)
        if busiest:
            label = "메모리" if args.by == "mem" else "CPU"
            print(f"[서버를 쓴 작업]  {label} 큰 것부터")
            print(
                "  " + pad("사용자", 12) + pad("작업", 18)
                + pad("CPU최고", 10, ">") + pad("CPU평균", 10, ">")
                + pad("메모리최고", 13, ">") + pad("표본", 8, ">")
            )
            for item in busiest:
                mine = "  (우리)" if item["is_ours"] else ""
                print(
                    "  " + pad(str(item["user_name"] or "-"), 12)
                    + pad((item["comm"] or "-")[:16], 18)
                    + pad(_num(item["cpu_peak"], 0, "%"), 10, ">")
                    + pad(_num(item["cpu_avg"], 0, "%"), 10, ">")
                    + pad(_num((item["rss_peak"] or 0) / 1024, 0, "MB"), 13, ">")
                    + pad(f"{item['samples']:,}", 8, ">") + mine
                )
            print()
            print("  CPU 평균은 **상위 목록에 들었던 표본들만의 평균**입니다.")
            print("  한가할 때는 목록에 못 들어 빠지므로 하루 평균보다 높게 나옵니다.")
            print()

        # -- NFS ------------------------------------------------------------
        mounts = scan_store.server_days.mounts(conn, since)
        if mounts:
            print("[NFS 마운트]")
            print(
                "  " + pad("마운트", 26) + pad("ops합", 13, ">")
                + pad("ops/s평균", 12, ">") + pad("왕복ms", 10, ">")
                + pad("대기ms", 10, ">")
            )
            for item in mounts:
                print(
                    "  " + pad(str(item["mount_point"])[:24], 26)
                    + pad(f"{int(item['total_ops'] or 0):,}", 13, ">")
                    + pad(_num(item["ops_avg"], 0), 12, ">")
                    + pad(_num(item["rtt_avg"], 2), 10, ">")
                    + pad(_num(item["queue_avg"], 2), 10, ">")
                )
            print()
            print("  대기(queue)가 왕복(rtt)보다 크면 병목은 파일서버가 아니라")
            print("  이쪽 RPC 슬롯입니다 - 그때 병렬을 줄이면 정확히 반대 처방입니다.")
    return 0


# -- status ----------------------------------------------------------------

def command_status(args) -> int:
    """지금 이 도구가 제대로 돌고 있나 - 판·수집·홈 결과 파일·야간 스캔·요약·DB 크기.

    읽기만 한다. 문제가 하나라도 있으면 1 (주의만 있으면 0)."""

    from smvwp import status_check

    data_dir = _resolve_or_fail(args.data_dir)
    try:
        config = config_module.load_config(data_dir)
    except config_module.ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    items = status_check.gather(data_dir, config)
    verdict = status_check.worst(items)
    print(f"== Storage Manager 상태: {verdict} ==")
    print(status_check.render(items))
    return 1 if verdict == status_check.BAD else 0


def command_diagnose(args) -> int:
    """실기 확인 항목을 한 번에 읽어 보고서 파일 하나로 (`smvwp.field_check`).

    읽기만 한다. 보고서는 지금 폴더(못 쓰면 집 폴더)에 남고, 그 파일을 그대로
    개발 쪽에 붙여 주면 된다 - 돌려주는 법은 보고서 맨 위에 있다."""

    from smvwp import field_check

    data_dir = _resolve_or_fail(args.data_dir)
    try:
        config = config_module.load_config(data_dir)
    except config_module.ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print("실기 점검 중... (읽기만 합니다. 절마다 한 줄, 오래 걸리면 10초마다 알립니다)",
          flush=True)
    started = time.monotonic()
    text = field_check.build(data_dir, config,
                             progress=lambda line: print(line, flush=True))
    print(f"점검 끝 - {time.monotonic() - started:.0f}초")
    print("")
    target = Path(args.out) if args.out else field_check.default_report_path()
    written = field_check.write(text, target)
    summary = text.split("== 요약 ==", 1)[1].split("\n== ", 1)[0]
    print("== 요약 ==" + summary.rstrip())
    print("")
    print(f"보고서: {written}")
    print("이 파일을 통째로 Claude 에게 붙여 주세요.")
    # 폐쇄망이라 파일을 못 꺼내면 - 요약의 수를 몇 글자로 (2026-12-06).
    from smvwp import feedback

    for line in field_check.code_band(field_check.code_lines_in(text),
                                      color=feedback.color_wanted(sys.stdout)):
        print(line)
    return 0


# -- loadtest ----------------------------------------------------------------


def command_loadtest(args) -> int:
    """부하 시험 - 우리가 내놓은 세기를 약한 것부터 잠깐씩 걸어 보고 잰다 (`smvwp.loadtest`).

    창의 '서버 부하 · 세기 > 부하 시험' 과 같은 것. 읽기만 한다. 3초마다 한 줄, 단계마다 한 줄,
    끝에 낮 · 밤 추천과 피드백 코드 세 줄(SM T… - 둘째 줄은 이 장비 사양). Ctrl+C 한 번이면 읽던
    폴더를 마치고 멈춘다. `--deep` 은 깊은 시험 (2026-12-13 - `loadtest` 문서의 '깊은 시험').

    매시 뜨는 낮 스캔이 돌고 있으면 안전 중지를 걸고, 멈추고 마무리까지 끝난 뒤 건다 - 시험이 도는
    동안 낮 cron 은 그 시각을 건너뛴다 (`loadtest_mark`). 밤 스캔 · 사람이 연 스캔은 건드리지 않는다."""

    import signal

    from smvwp import feedback, loadtest, server_spec

    data_dir = _resolve_or_fail(args.data_dir)
    try:
        config = config_module.load_config(data_dir)
    except config_module.ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    deep = bool(getattr(args, "deep", False))
    if args.seconds is None:
        args.seconds = loadtest.DEEP_STEP_SECONDS if deep else loadtest.DEFAULT_STEP_SECONDS
    seconds = max(5, int(args.seconds))

    def say(kind, payload):
        if kind == "plan":
            steps = payload["steps"]
            kind_text = "깊은 시험" if deep else "부하 시험"
            more = (f" · 두 번씩 재서 합침 · 끝에 한계 찾기 {payload.get('extra') or 0}단계까지" if deep else "")
            print(f"{kind_text} - {len(steps) - 1}단계 · 단계마다 {seconds}초{more} · 약 "
                  f"{payload['seconds'] // 60 + 1}분 (읽기만 합니다. Ctrl+C 로 멈춤)", flush=True)
            result = payload.get("result")
            spec = result.server() if result is not None else None
            if spec is not None:
                print(f"  이 장비: {server_spec.text(spec)}", flush=True)
            for step in steps:
                if step.lanes:
                    print(f"  {step.label:>6}  {loadtest.step_name(step.names)} - 볼륨 {step.lanes}갈래 x "
                          f"{step.workers}스레드 = 동시 {step.requests}", flush=True)
        elif kind == "phase" and payload["phase"] == "measure":
            key = payload["key"]
            print(f"[{payload['index']}] {'바탕 (안 걸음)' if key == 'base' else key + ' 거는 중'} "
                  f"- {payload['seconds']:.0f}초", flush=True)
        elif kind == "sample":
            line = loadtest.sample_text(payload.get("sample") or {})
            if payload.get("seen") is not None:
                line += "  |  " + loadtest.seen_text(payload["seen"], payload.get("elapsed") or 0)
            print(f"    {payload['elapsed']:4.0f}초  {line}", flush=True)
        elif kind == "step":
            print(f"  -> {loadtest.step_text(payload['step'])}", flush=True)
        elif kind == "round":
            print(f"둘째 바퀴 - 첫 바퀴에서 괜찮던 {len(payload.get('steps') or [])}단계를 한 번 더 "
                  f"(남의 일이 오르내린 우연을 가리려고)", flush=True)
        elif kind == "yield":
            state = payload.get("state")
            run = str(payload.get("run_id") or "")[:8]
            waited = int(payload.get("waited") or 0)
            if state == loadtest.YIELD_ASKED:
                print(f"낮 스캔(run {run})이 도는 중 - 안전 중지를 요청했습니다. 멈추고 마무리할 때까지 "
                      f"기다립니다 (최대 {loadtest.YIELD_WAIT_SECONDS // 60}분, 그동안 낮 cron 은 건너뜀)",
                      flush=True)
            elif state == loadtest.YIELD_FINISHING:
                print(f"  낮 스캔이 잠금을 놓았습니다 - 마무리(요약 · 헬스체크 · 보고서)를 기다립니다 "
                      f"({waited}초째)", flush=True)
            elif state == loadtest.YIELD_CLEAR:
                print(f"  낮 스캔이 멈췄습니다 ({waited}초 기다림) - 시험을 시작합니다", flush=True)
            elif state == loadtest.YIELD_TIMEOUT:
                print(f"  {waited // 60}분을 기다려도 낮 스캔이 멈추지 않아 걸지 않습니다", flush=True)
            elif state == loadtest.YIELD_TAKEN:
                print(f"  그사이 다른 스캔(run {run}, {payload.get('by') or '?'})이 시작돼 걸지 않습니다",
                      flush=True)
        elif kind == "added":
            step = payload.get("step")
            if step is not None and step.limit:
                print(f"한계 찾기 - {step.label} (볼륨보다 많은 갈래 - 여유만 보고 추천에는 안 넣음)",
                      flush=True)

    test = loadtest.LoadTest(data_dir, config, step_seconds=seconds, on_event=say, deep=deep, make_way=True)

    def stop(_signum, _frame):
        print("\n멈춤 요청 - 읽던 폴더를 마치고 멈춥니다", flush=True)
        test.request_stop()

    previous = signal.signal(signal.SIGINT, stop)
    try:
        result = test.run()
    finally:
        signal.signal(signal.SIGINT, previous)
    print("")
    print(f"끝: {loadtest.END_NAMES.get(loadtest.END_CHARS.get(result.end, 'e'), result.end)}"
          + (f" - {result.error}" if result.error else ""))
    print("베스트 수치 - 세기 창(또는 config.json settings)에 넣을 값")
    for best in loadtest.best_values(result):
        print("  " + loadtest.best_text(best, loadtest.result_cpus(result)))
    lines = result.code_lines()
    title = "★ 부하 시험 코드 ★  아래 줄(SM T…)을 모두 Claude 에게 넘겨 주세요 - 어려우면 첫 줄과 둘째 줄만"
    if feedback.active():
        feedback.note_codes(title, lines)
    else:
        for line in feedback.band(title, lines, color=feedback.color_wanted(sys.stdout)):
            print(line)
    return 0


# -- usage -----------------------------------------------------------------
#
# 이 도구를 어떻게 안착시킬지가 아직 미지수다 - 몇 명이 쓸지, 무엇을 보러
# 들어오는지, 스캔을 직접 돌리는 사람이 있는지. 감으로 정하면 아무도 안 쓰는
# 기능에 공을 들이게 된다.


def command_usage(args) -> int:
    from smvwp import formatting, scan_store
    from smvwp.reports import pad
    from datetime import datetime, timedelta, timezone

    data_dir = _resolve_or_fail(args.data_dir)
    since = (datetime.now(timezone.utc) - timedelta(days=args.days)).isoformat()

    with scan_store.session(data_dir) as conn:
        people = scan_store.usage_by_user(conn, since=since)
        actions = scan_store.usage_by_action(conn, since=since)
        if not people:
            print(f"최근 {args.days}일 사용 기록이 없습니다.")
            print("GUI 를 한 번도 열지 않았거나, 이 기능이 붙기 전 기간입니다.")
            return 0

        print(f"== 사용 현황 최근 {args.days}일 ==  쓴 사람 {len(people)}명")
        print()

        print("[사람별]")
        print(
            "  " + pad("사용자", 14) + pad("횟수", 8, ">") + pad("쓴 날", 8, ">")
            + "  " + pad("처음", 20) + pad("마지막", 20)
        )
        for row in people:
            print(
                "  " + pad(str(row["user_name"] or "-"), 14)
                + pad(f"{row['events']:,}", 8, ">")
                + pad(f"{row['days']:,}", 8, ">")
                + "  " + pad(formatting.local_minute_text(row["first_seen"]), 20)
                + pad(formatting.local_minute_text(row["last_seen"]), 20)
            )
        print()
        print("  '쓴 날'이 횟수보다 중요합니다. 하루에 열 번 연 사람과 열흘 동안")
        print("  매일 한 번 연 사람은 횟수가 같아도 전혀 다른 이야기입니다 -")
        print("  뒤쪽만이 이 도구가 일과에 들어갔다는 뜻입니다.")
        print()

        print("[무엇을 하러 들어오나]")
        print(
            "  " + pad("행동", 18) + pad("횟수", 8, ">") + pad("쓴 사람", 9, ">")
            + "  " + pad("마지막", 20)
        )
        for row in actions:
            print(
                "  " + pad(str(row["action"]), 18)
                + pad(f"{row['events']:,}", 8, ">")
                + pad(f"{row['users']:,}", 9, ">")
                + "  " + pad(formatting.local_minute_text(row["last_seen"]), 20)
            )
        print()
        print("  쓴 사람 수를 함께 봅니다. 한 사람이 백 번 쓴 기능과 열 사람이")
        print("  열 번씩 쓴 기능은 같은 숫자라도 뜻이 다릅니다.")

        if args.recent:
            print()
            print("[최근 기록]")
            for row in scan_store.usage_events(conn, since=since, limit=args.recent):
                detail = f"  {row['detail']}" if row["detail"] else ""
                print(
                    "  " + pad(formatting.local_minute_text(row["happened_at"]), 20)
                    + pad(str(row["user_name"] or "-"), 14)
                    + str(row["action"]) + detail
                )
    return 0


# -- scan ------------------------------------------------------------------

def scan_logging() -> None:
    """스캔이 도는 동안의 줄(부하 한 줄·계정 시작/끝·쉼)을 터미널(cron 이면 로그 파일)로.

    예전에는 로깅을 설정하지 않아 INFO 줄이 하나도 안 나왔다 - 밤새 도는 동안 터미널에는
    아무것도 없고, 끝나야 요약 몇 줄이 나왔다. 경고만 파이썬 기본 처리로 새어 나갔다."""

    import logging

    root = logging.getLogger()
    if any(getattr(h, "_smvwp_scan", False) for h in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%m-%d %H:%M:%S"))
    handler._smvwp_scan = True
    # 피드백 코드가 켜져 있으면 경고·오류는 그쪽이 `[SM W-…]` 로 찍는다 - 두 번 나오지 않게.
    from smvwp import feedback

    handler.addFilter(lambda record: not feedback.shows(record))
    root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)


def command_scan(args) -> int:
    from smvwp import nightly_scan, scan_store

    data_dir = _resolve_or_fail(args.data_dir)

    if args.stop:
        if nightly_scan.request_stop(data_dir, by=scan_store.runs.STOP_TERMINAL):
            print("중지를 요청했습니다. 실행 중인 스캔이 다음 체크포인트에서 안전하게 멈춥니다.")
            return 0
        print("현재 실행 중인 야간 스캔이 없습니다.")
        return 1

    try:
        config = config_module.load_config(data_dir)
    except config_module.ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.status:
        return _print_scan_status(data_dir, config)

    # 설정 파일을 고치지 않고 이번 실행만 다른 엔진으로 잰다. 두 방법을 같은
    # 밤에 번갈아 돌려 비교할 때 쓴다.
    if args.engine:
        config.settings.scan_engine = args.engine

    only = []
    for wanted in args.account:
        found = [account for account in config_module.enabled_accounts(config) if wanted in (account.name, account.account_id)]
        if not found:
            print(f"ERROR: 스캔하는 계정에 '{wanted}' 이(가) 없습니다 - "
                  + ", ".join(account.name for account in config_module.enabled_accounts(config)), file=sys.stderr)
            return 1
        only.append(found[0].account_id)
    if only:
        args.now = True      # 고른 계정은 지금 잰다

    scan_logging()
    if args.daytime:
        # cron 의 낮 줄 - 밤이면·꺼져 있으면·이미 돌고 있으면 조용히 물러난다.
        triggered_by = nightly_scan.TRIGGER_DAYTIME
    else:
        triggered_by = "terminal" if args.now else "cron"
    # cron 으로 뜬 야간 실행만 기다린다. 낮에 사람이 눌러 둔 스캔이 아직 돌고 있으면 그것이
    # 야간 창을 보고 물러나는데, 재던 디렉터리를 마저 끝내느라 시간이 걸린다. 여기서 안
    # 기다리면 그날 밤을 통째로 잃는다. `--wait-lock` 은 `setup_cron` 이 다시 띄울 때 - 안전
    # 중지를 건 옛 스캔이 잠금을 놓기를 기다렸다가 이어받는다 (2026-12-09).
    if args.wait_lock is not None:
        lock_wait = max(0.0, float(args.wait_lock))
    else:
        lock_wait = 0.0 if (args.now or args.daytime) else nightly_scan.DEFAULT_LOCK_WAIT_SECONDS
    summary = nightly_scan.run_nightly_scan(
        data_dir,
        config,
        triggered_by=triggered_by,
        bypass_window=args.now or args.daytime,
        full_power=args.full,
        parallel_accounts=args.parallel,
        lock_wait_seconds=lock_wait,
        only=only,
    )

    if not summary.started:
        print(f"실행하지 않음: {summary.reason}")
        return 0

    # 동시 계정 수가 왜 그 값인지를 같이 적는다 - 숫자만 보면 주말이라 3인
    # 것인지 설정이 잘못된 것인지 구분이 안 된다.
    if summary.daytime:
        night = "낮 방식"
    else:
        night = "주말 밤" if summary.weekend_night else "평일 밤"
    # 부하 안전장치 (`loadguard`) - 멈춘 수 · 쉰 시간 · 낮춘 수 (처음 세기 -> 가장 낮게)
    if summary.guard_holds:
        night += (f" · 부하 안전장치 {summary.guard_holds}번 멈춤 "
                  f"({summary.guard_held_seconds / 60:.0f}분 쉼)")
    if summary.guard_steps_down:
        night += (f" · {summary.guard_steps_down}번 낮춤 "
                  f"({summary.guard_top} -> 가장 낮게 {summary.guard_lowest})")
    print(
        f"상세 스캔 종료 (run_id={summary.run_id}, 상태={summary.status}, "
        f"{night} · 동시 볼륨={summary.parallel_accounts} · "
        f"엔진={config.settings.scan_engine})"
    )
    for outcome in summary.accounts:
        print(
            f"  - {outcome.account_name}: 기준선 세대 {outcome.baseline_generation} "
            f"({outcome.baseline_status})"
        )
    code = 0 if summary.status in (nightly_scan.STATUS_COMPLETED, nightly_scan.STATUS_PAUSED) else 1
    if any(outcome.stuck for outcome in summary.accounts):
        _leave_now(code)
    return code


def _leave_now(code: int) -> None:
    """답 없는 저장소에 붙들려 두고 온 갈래가 있다 - 파이썬은 끝날 때 그것이 돌아오기를 끝없이 기다린다. 할 일은 다
    했고 기록도 닫았으니 기다리지 않고 나간다."""

    import logging
    import os

    from smvwp import feedback

    feedback.say_goodbye()
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            pass
    os._exit(code)


def _fmt_seconds(value) -> str:
    if value is None:
        return "-"
    if value < 60:
        return f"{value:.0f}초"
    if value < 3600:
        return f"{value / 60:.1f}분"
    return f"{value / 3600:.1f}시간"


def _print_scan_status(data_dir, config) -> int:
    """스캔을 돌리지 않고 "지금 어디까지 갔고 왜 더딘지"를 출력한다.

    화면과 보고서는 "얼마나 갔나"만 보여 준다. 밤새 돌았는데 한 계정만 갔을 때
    필요한 것은 **왜 안 갔나**이고, 그 답은 대개 두 숫자에 있다 - 분할로 생긴
    작업 비율과 체크포인트 하나에 걸린 시간.
    """

    from smvwp import formatting, scan_store

    # 어느 엔진으로 재고 있는지부터 적는다. 설정 파일을 열어 보지 않으면 알 수
    # 없었는데, "지금 du 로 도는 건가 순회로 도는 건가"는 속도를 이야기할 때
    # 가장 먼저 나오는 질문이다.
    engine = config.settings.scan_engine
    engine_note = "파이썬 순회" if engine == config_module.SCAN_ENGINE_PYTHON else "du 실행"
    print(f"측정 엔진  {engine} ({engine_note})")
    print()

    with scan_store.session(data_dir) as conn:
        run = scan_store.latest_run(conn)
        if run is None:
            print("아직 실행된 스캔이 없습니다.")
            return 0

        keys = run.keys()
        parallel = run["parallel_accounts"] if "parallel_accounts" in keys else None
        weekend = run["weekend_night"] if "weekend_night" in keys else None
        night = "-"
        if weekend is not None:
            night = "주말 밤" if weekend else "평일 밤"
        print(f"최근 실행  {run['run_id']}  상태={run['status']}")
        started = formatting.local_datetime_text(run["started_at"])
        ended = formatting.local_datetime_text(run["ended_at"])
        print(f"  시작 {started}  종료 {ended}")
        print(f"  {night} · 동시 볼륨 {parallel or 1}개")
        print()

        header = (
            f"{'계정':<20}{'완료':>7}{'대기':>7}{'분할':>7}{'실패':>7}"
            f"{'분할로생긴작업':>16}{'중앙시간':>11}{'최장':>11}"
        )
        print(header)
        print("-" * 92)

        for account in config.accounts:
            state = scan_store.get_account_state(conn, account.account_id)
            diag = scan_store.diagnose_account(
                conn, account.account_id, state.working_generation
            )
            if not diag.total:
                print(f"{account.name:<20}{'아직 시작 안 함':>7}")
                continue
            print(
                f"{account.name:<20}{diag.done:>7,}{diag.pending:>7,}"
                f"{diag.split:>7,}{diag.error:>7,}"
                f"{diag.from_split:>10,} ({diag.split_ratio * 100:>3.0f}%)"
                f"{_fmt_seconds(diag.median_seconds):>11}"
                f"{_fmt_seconds(diag.slowest_seconds):>11}"
            )
            if diag.last_path:
                print(f"{'':<20}마지막: {diag.last_path}")

        print()
        budget = config.settings.detail_task_timeout_seconds
        print(f"디렉터리 하나당 시간 예산: {_fmt_seconds(budget)}")
        print()
        print("읽는 법")
        print("  · '분할로 생긴 작업' 비율이 높다 = 시간 초과가 반복됐다는 뜻입니다.")
        print("    분할하면 그 서브트리를 **처음부터 다시** 걷습니다 - 여기가 높으면")
        print("    같은 파일을 여러 번 세고 있는 것이라, 시간 예산을 늘리는 편이")
        print("    오히려 빠릅니다 (du -k는 시간 초과가 나도 그때까지 출력한 것을")
        print("    저장하므로, 예산을 늘려도 잃는 것이 없습니다).")
        print("  · '중앙 시간'이 시간 예산에 가깝다 = 대부분이 예산을 다 쓰고 잘렸다는")
        print("    뜻입니다. 같은 결론입니다.")
        print("  · 밤에는 서로 다른 볼륨을 동시에 돕니다 (기본 8개까지, 볼륨마다 프로세스).")
        print("    같은 볼륨의 계정은 하나씩이라, 한 볼륨에 몰린 큰 계정이 밤을 다 쓰면")
        print("    나머지는 낮 스캔(scan --daytime)이 약하게 잇습니다.")
    return 0


# -- notify ----------------------------------------------------------------

def command_notify(args) -> int:
    from smvwp import notifier

    return notifier.main_with_args(args)


# -- 진입점 -----------------------------------------------------------------

def command_probe(args) -> int:
    """지정 경로를 여러 각도로 재고 **짧은 코드**로 요약한다.

    폐쇄망에서 사람이 화면을 보고 옮겨 적는다는 전제로 만들었다. 그래서 기본
    출력이 세 줄이고, 상세 표는 그 아래에 참고용으로만 붙는다.
    """

    from smvwp import probe

    seconds = args.seconds if args.seconds else probe.DEFAULT_SLICE_SECONDS
    target = Path(args.path).expanduser()
    if not target.is_dir():
        print(f"ERROR: 디렉터리가 아닙니다: {target}", file=sys.stderr)
        return 1

    accounts = []
    volume_key = None
    needs_peers = not args.no_peers and not (args.peer and args.peer2)
    if needs_peers:
        # 이웃 계정을 찾으려면 설정이 필요하다. 없어도 진단 자체는 돌아간다 -
        # 그 경우 L·M 이 0(재지 못함)으로 남을 뿐이다. 진단을 통째로 못 돌리는
        # 것보다 그 두 칸이 비는 편이 낫다.
        data_dir = paths.resolve_data_dir(args.data_dir)
        if data_dir is None:
            print("(데이터 디렉터리를 몰라 이웃 계정 비교는 건너뜁니다. "
                  "--peer/--peer2 로 직접 줄 수 있습니다)")
        else:
            try:
                accounts = config_module.load_config(data_dir).accounts
                volume_key = paths.volume_key
            except Exception as exc:  # 설정이 깨졌어도 진단은 계속한다
                print(f"(설정을 읽지 못해 이웃 계정 비교는 건너뜁니다: {exc})")

    say = (lambda message: None) if args.codes_only else print
    if not args.codes_only:
        sweeps = (
            probe.QUICK_THREAD_SWEEP + probe.QUICK_PROCESS_SWEEP if args.quick
            else probe.THREAD_SWEEP + probe.PROCESS_SWEEP
        )
        pieces = len(sweeps) + 1
        pairs = 3 * 5
        print(f"대상: {target}")
        print(
            f"예상 소요: 전체 순회 1회 + du 2회(앞뒤) + 조각 {pieces + pairs}개"
            f"(조각당 {seconds:.0f}초) ≈ 순회시간 + du시간 + "
            f"{int((pieces + pairs) * seconds) // 60}분"
        )
        print("이 명령은 아무것도 쓰지 않습니다 (읽기 전용).")
        print("-" * 60)

    result = probe.run_probe(
        str(target),
        accounts=accounts,
        volume_key=volume_key,
        slice_seconds=seconds,
        workers=args.workers,
        quick=args.quick,
        process_threads=args.process_threads,
        peer_same_filer=args.peer,
        peer_other_filer=args.peer2,
        log=say,
    )

    if not args.codes_only:
        print("-" * 60)
    print(probe.format_transfer(result))
    if not args.codes_only:
        print(probe.format_detail(result))
        print("")
        print("위의 CODE / CPU / VAL 줄만 옮겨 주시면 됩니다 (줄 이름도 함께).")
    return 0


def command_search_bench(args) -> int:
    """이미 모아 둔 이름 목록으로 이름 검색이 얼마나 걸리나 - 읽기만 한다 (스토리지는 안 건드린다)."""

    from smvwp import search_bench

    data_dir = _resolve_or_fail(args.data_dir)
    bench = search_bench.run(data_dir, sample_mb=args.sample_mb, full=args.full,
                             say=lambda line: print(f"  … {line}", flush=True))
    print()
    for line in search_bench.report_lines(bench):
        print(line)
    print()
    print("이 줄을 보내 주세요:")
    print(f"[{search_bench.code_line(bench)}]")
    return 0


def command_fb(args) -> int:
    from smvwp import feedback

    text = " ".join(args.code)
    rev = args.rev
    sent = feedback.version_in(text)
    if rev is None and sent and sent != feedback.version_code():
        # 그 장비가 받은 zip 은 옛 판 - 줄 번호가 다르니 그 판의 소스로 되짚는다.
        rev = feedback.commit_for_version(sent)
        if rev:
            print(f"판 V{sent} -> 커밋 {rev[:8]} 의 소스로 되짚습니다")
        else:
            print(f"판 V{sent} 의 커밋을 못 찾아 지금 소스로 되짚습니다 (줄이 어긋날 수 있음 - --rev <커밋>)")
    sources = feedback.git_sources(rev) if rev else feedback.working_tree_sources()
    for line in feedback.decode(text, sources):
        print(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    import smvwp

    parser = argparse.ArgumentParser(
        prog="smvwp_cli.py", description="Storage Manager VWP"
    )
    # 폐쇄망에서 어느 판이 깔렸는지 (git 이 없다).
    parser.add_argument("--version", action="version", version=f"smvwp {smvwp.__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_data_dir(target):
        target.add_argument(
            "--data-dir",
            help="데이터 디렉터리 (미지정 시 STORAGE_MANAGER_DATA_DIR 또는 저장된 위치)",
        )

    gui = sub.add_parser("gui", help="관리 GUI 실행")
    _add_data_dir(gui)
    gui.add_argument(
        "--view-only", "--readonly", "--read-only", dest="view_only", action="store_true",
        help="보기만 한다 - 수집·상세 스캔을 시작하지 않고 결과 파일만 읽는다, 설정도 쓰지 "
             "않는다 (데이터 폴더에 쓸 수 없으면 저절로 이렇게 뜬다)",
    )
    gui.add_argument(
        "--accounts", action="append", metavar="계정,계정",
        help="이 계정만 보기 전용으로 - 이름 · 계정 id · 경로, 쉼표로 여럿, * ? 로 여럿",
    )
    gui.add_argument(
        "--userset", metavar="세트",
        help="usersets.conf 에 정해 둔 계정 세트만 보기 전용으로 (smvwp_cli.py usersets 로 확인)",
    )
    gui.set_defaults(func=command_gui)

    usersets = sub.add_parser(
        "usersets", help="계정 세트(usersets.conf) - 세트마다 어느 계정이 맞는지 (gui --userset)"
    )
    _add_data_dir(usersets)
    usersets.set_defaults(func=command_usersets)


    collect = sub.add_parser("collect", help="15분 경량 수집 1회 (cron용)")
    _add_data_dir(collect)
    collect.set_defaults(func=command_collect)

    cron = sub.add_parser(
        "cron", help="cron 걸기 · 내리기 · 보기 - 지금 상태와 바꿀 것을 보이고 바로 바꾼다 (setup_cron.csh)"
    )
    _add_data_dir(cron)
    cron.add_argument("--collector-only", action="store_true",
                      help="15분 수집만 건다 - 밤 · 낮 줄은 지운다 (밤은 창이 지킬 때)")
    cron.add_argument("--remove", action="store_true",
                      help="이 도구의 줄 셋을 내린다 (업데이트 전에) - 다른 줄은 그대로")
    cron.add_argument("--show", action="store_true", help="보기만 한다")
    cron.add_argument("--yes", action="store_true", help="예전 호환 - 이제 묻지 않으므로 붙여도 같다")
    cron.add_argument("--wait", action="store_true",
                      help="멈추기 기다림 · 준비 · 다시 띄우기를 여기서 끝까지 본다 (없으면 뒤에서 - 바로 끝남)")
    # 뒤에서 이어 하는 프로세스 (`setup_cron` 이 띄운다) - 사람이 칠 일은 없다.
    cron.add_argument("--finish-from", default=None, help=argparse.SUPPRESS)
    cron.set_defaults(func=command_cron)

    prepare = sub.add_parser(
        "prepare", help="업데이트 뒤 한 번 - DB 를 새 판에 맞추고 창이 읽을 요약을 미리 남긴다"
    )
    _add_data_dir(prepare)
    prepare.set_defaults(func=command_prepare)

    load = sub.add_parser("load", help="쌓인 서버 부하 이력 보기")
    _add_data_dir(load)
    load.add_argument(
        "--days", type=int, default=7, help="며칠치를 볼지 (기본 7)"
    )
    load.add_argument(
        "--by",
        choices=["cpu", "mem"],
        default="cpu",
        help="작업 목록 정렬 기준 (기본 cpu)",
    )
    load.add_argument(
        "--limit", type=int, default=15, help="작업 목록 줄 수 (기본 15)"
    )
    load.set_defaults(func=command_load)

    from smvwp import export as export_module

    export = sub.add_parser(
        "export", help="스캔 결과를 CSV · JSON 으로 (읽기 전용)", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="\n".join(f"  {name:<9} {table.about}" for name, table in export_module.TABLES.items()))
    _add_data_dir(export)
    export.add_argument("what", choices=list(export_module.TABLES), help="무엇을")
    export.add_argument("--account", action="append", help="이 계정만 (이름, 여러 번 적을 수 있음)")
    export.add_argument("--format", choices=export_module.FORMATS, default="csv", help="기본 csv")
    export.add_argument("--out", help="쓸 파일 (없으면 화면에). 있는 파일은 덮어쓰지 않습니다")
    export.set_defaults(func=command_export)

    status = sub.add_parser("status", help="지금 제대로 돌고 있나 (수집·홈 결과 파일·야간 스캔)")
    _add_data_dir(status)
    status.set_defaults(func=command_status)

    diagnose = sub.add_parser(
        "diagnose", help="실기 확인 항목을 한 번에 읽어 보고서 파일로 (읽기 전용)"
    )
    _add_data_dir(diagnose)
    diagnose.add_argument("--out", help="보고서 파일 (기본: 지금 폴더의 smvwp_check_<호스트>_<시각>.txt)")
    diagnose.set_defaults(func=command_diagnose)

    loadtest_parser = sub.add_parser(
        "loadtest", help="부하 시험 - 우리 세기를 약한 것부터 잠깐씩 걸어 보고 낮 · 밤 추천 (읽기만)"
    )
    _add_data_dir(loadtest_parser)
    loadtest_parser.add_argument("--seconds", type=int, default=None,
                                 help="단계마다 몇 초 걸까 (기본 40, 깊은 시험은 90 - 바탕은 그 절반)")
    loadtest_parser.add_argument("--deep", action="store_true",
                                 help="깊은 시험 - 볼륨 x 스레드 격자를 두 번씩 재서 합치고, 설정 밖 더 센 세기까지")
    loadtest_parser.set_defaults(func=command_loadtest)

    usage = sub.add_parser("usage", help="누가 이 도구를 얼마나 쓰는지")
    _add_data_dir(usage)
    usage.add_argument("--days", type=int, default=30, help="며칠치를 볼지 (기본 30)")
    usage.add_argument(
        "--recent", type=int, default=0, help="최근 기록을 N줄 함께 보기"
    )
    usage.set_defaults(func=command_usage)

    scan = sub.add_parser("scan", help="야간 상세 스캔 (cron용)")
    _add_data_dir(scan)
    scan.add_argument(
        "--now",
        action="store_true",
        help="시간창(22:00~06:00)을 무시하고 지금 실행 - 터미널 직접 실행용 진단/복구 경로",
    )
    scan.add_argument(
        "--account",
        action="append",
        default=[],
        metavar="계정",
        help=(
            "이 계정만 지금 잰다 (여러 번 쓸 수 있고 쓴 차례로 - 백업 · 프로젝트를 가리지 않는다). 낮이면 낮 "
            "방식으로 고른 것만, 밤 시간창 안이면 고른 것을 먼저 재고 나머지도 잇는다."
        ),
    )
    scan.add_argument(
        "--daytime",
        action="store_true",
        help=(
            "낮 스캔 (cron 의 06~21시 줄) - 이번 하루에 밤이 못 끝낸 계정만, 약하게, 부하가 "
            "문턱을 넘으면 쉬며. 밤이거나 설정이 꺼져 있거나 이미 돌고 있으면 그냥 끝난다."
        ),
    )
    scan.add_argument(
        "--full",
        action="store_true",
        help="낮에 --now 로 돌릴 때도 밤 방식(세게, 쉬지 않고) - 진단용",
    )
    # setup_cron 이 다시 띄울 때만 붙인다 - 잠금이 비기를 이만큼(초) 기다린다. 사람이 쓸 것이
    # 아니라 도움말에는 숨긴다.
    scan.add_argument("--wait-lock", type=float, default=None, help=argparse.SUPPRESS)
    scan.add_argument("--stop", action="store_true", help="실행 중인 스캔에 안전 중지 요청")
    scan.add_argument(
        "--status",
        action="store_true",
        help="스캔을 돌리지 않고 진행 상황만 진단해서 출력 (왜 더딘지 포함)",
    )
    scan.add_argument(
        "--parallel",
        type=int,
        default=None,
        metavar="N",
        help=(
            "계정 N개를 동시에 스캔한다 (기본: 설정값). 한 볼륨에서는 밤 · 휴일에 "
            "설정(night_volume_accounts, 기본 3)까지, 평일 낮에는 하나씩 돈다. 결과는 "
            "보고서의 '스캔 중 리소스 변화'에서 확인한다."
        ),
    )
    scan.add_argument(
        "--engine",
        choices=config_module.SCAN_ENGINES,
        default=None,
        help=(
            "이번 실행만 다른 측정 엔진을 쓴다 (기본: 설정값). "
            "python=파이썬 순회(빠름), du=du -k 실행(nice/ionice가 듣는다). "
            "설정 파일은 건드리지 않는다."
        ),
    )
    scan.set_defaults(func=command_scan)

    probe = sub.add_parser(
        "probe",
        help="지정 경로를 여러 각도로 재고 짧은 진단 코드로 요약 (읽기 전용)",
    )
    _add_data_dir(probe)
    probe.add_argument("--path", required=True, help="진단 대상 디렉터리")
    probe.add_argument(
        "--seconds", type=float, default=None,
        help="시간을 잘라 재는 조각 하나의 길이(초). 기본 15",
    )
    probe.add_argument(
        "--workers", type=int, default=4,
        help="순회 스레드 수 (기본 4 - 야간 스캔이 쓰는 값과 같게)",
    )
    probe.add_argument(
        "--quick", action="store_true",
        help="스레드/프로세스 확장을 x1/x4만 본다 (시간 절반)",
    )
    probe.add_argument(
        "--process-threads", type=int, default=2,
        help=(
            "프로세스 측정에서 프로세스마다 쓸 스레드 수 (기본 2). "
            "프로세스 수 × 이 값이 총 동시 요청 수가 된다."
        ),
    )
    probe.add_argument(
        "--peer", default=None,
        help="같은 파일러의 다른 볼륨 경로 (미지정 시 계정 목록에서 자동으로 찾음)",
    )
    probe.add_argument(
        "--peer2", default=None,
        help="다른 파일러의 경로 (미지정 시 계정 목록에서 자동으로 찾음)",
    )
    probe.add_argument(
        "--no-peers", action="store_true",
        help="이웃 계정 비교(L·M)를 아예 건너뛴다",
    )
    probe.add_argument(
        "--codes-only", action="store_true",
        help="진행 로그 없이 옮겨 적을 세 줄만 출력",
    )
    probe.set_defaults(func=command_probe)

    bench = sub.add_parser(
        "search-bench", help="이름 검색이 얼마나 걸리나 - 모아 둔 이름 목록만 읽어 잰다 (색인이 필요한가)"
    )
    _add_data_dir(bench)
    bench.add_argument("--sample-mb", type=int, default=256,
                       help="가장 큰 목록에서 잴 앞부분 (푼 크기 MB, 기본 256)")
    bench.add_argument("--full", action="store_true",
                       help="예상이 아니라 모든 계정 목록을 실제로 끝까지 훑어 잰다 (몇 분 걸릴 수 있음)")
    bench.set_defaults(func=command_search_bench)

    notify = sub.add_parser("notify", help="트레이 알림기")
    _add_data_dir(notify)
    notify.add_argument("--poll-seconds", type=int, default=60)
    notify.add_argument("--install-autostart", action="store_true", help="로그인 시 자동 시작 등록")
    notify.add_argument("--remove-autostart", action="store_true", help="로그인 자동 시작 해제")
    notify.add_argument("--status", action="store_true", help="미확인 알림 수만 출력하고 종료")
    notify.set_defaults(func=command_notify)

    fb = sub.add_parser(
        "fb", help="터미널의 [SM ...] 피드백 코드를 소스의 자리로 되짚는다 (개발 쪽에서)"
    )
    fb.add_argument("code", nargs="+", help="대괄호 안 글자 (여러 개, 소문자도 됨)")
    fb.add_argument("--rev", default=None,
                    help="코드를 보낸 장비의 판이 지금 소스와 다르면 그 판의 git 커밋")
    fb.set_defaults(func=command_fb)

    return parser


# 관리자만 하는 명령 - `admin_user.refusal` 의 '관리자(jioh)만 ... 수 있습니다' 에 들어갈 말.
ADMIN_ONLY = {
    "collect": "수집을 돌릴",
    "prepare": "업데이트 준비(prepare)를 할",
    "scan": "상세 스캔을 돌리거나 멈출",
    "cron": "cron 을 등록할",
    "loadtest": "부하 시험을 걸",
}
# 관리자가 아니라 멈췄을 때의 끝 코드 - cron 로그에서 다른 실패와 갈라 보이게.
NOT_ADMIN_EXIT = 3


def _admin_only_what(args) -> Optional[str]:
    """이 명령이 관리자만 하는 것이면 그 말, 아니면 None (보기만 하는 갈래는 누구나)."""

    if args.command == "scan" and getattr(args, "status", False):
        return None
    if args.command == "cron" and (getattr(args, "show", False) or getattr(args, "remove", False)):
        # 보기, 그리고 **자기** crontab 의 우리 줄 지우기 - 남의 cron 은 어차피 못 건드린다.
        return None
    return ADMIN_ONLY.get(args.command)


def admin_gate(args) -> Optional[int]:
    """관리자가 아니면 설정 · 사용 기록을 쓰지 않게 하고, 바꾸는 명령은 까닭을 말하고 멈춘다.

    2026-12-08 사용자 결정 - cron 과 파일 수정은 관리자(`admin_users`, 처음 값 jioh)만.
    창(`gui`)은 `gui_start` 가 보기 전용으로 띄운다. 멈췄으면 끝 코드, 아니면 None."""

    if args.command in ("fb", "gui"):
        return None
    data_dir = paths.resolve_data_dir(getattr(args, "data_dir", None))
    if data_dir is None:
        return None   # 명령마다 '데이터 디렉터리를 찾을 수 없습니다' 로 멈춘다
    from smvwp import admin_user, usage_log

    admins = admin_user.admins_in(data_dir)
    if admin_user.is_admin(admins):
        return None
    config_module.set_read_only(True)
    usage_log.set_enabled(False)
    what = _admin_only_what(args)
    if what is None:
        return None
    print(f"ERROR: {admin_user.refusal(what, admins)}", file=sys.stderr)
    return NOT_ADMIN_EXIT


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    refused = admin_gate(args)
    if refused is not None:
        return refused
    return args.func(args)


def run(argv=None) -> int:
    """터미널·cron 에서 들어오는 길 - 피드백 코드를 켜고, 빠진 실행 권한을 되살리고 main.

    압축을 다시 풀어 run.csh 등의 실행 권한이 빠져도, cron 의 collect 가 15분 안에
    이 길로 돌며 되살린다 (`paths.restore_exec_bits`)."""

    from smvwp import feedback

    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[0] if argv and not argv[0].startswith("-") else ""
    if command != "fb":
        feedback.install(command)
    paths.restore_exec_bits(Path(__file__).resolve().parent)
    try:
        return main(argv)
    except Exception:
        if feedback.active():
            import logging

            logging.getLogger("smvwp_cli").exception("처리되지 않은 오류로 끝남 (%s)", command or "-")
        raise


if __name__ == "__main__":
    raise SystemExit(run())
