"""시험 전체에 걸리는 것.

관리자 (`smvwp.admin_user`, 2026-12-08) - 수집 · 스캔 · 설정 쓰기는 관리자 계정(처음 값 jioh)만
한다. 시험을 돌리는 계정(개발 PC, CI 의 runner)은 jioh 가 아니므로, 시험은 늘 관리자로 돈다.
관리자가 아닐 때를 보는 시험은 `admin_user.current_user` 를 다시 바꿔 끼운다
(`tests/test_admin_cron.py`).
"""

import gc
import os
import sys

import pytest

from tests.support import drop_new_windows, top_level_windows


# PySide6 로 돌 때는 GC 를 시험 사이에만 (`_free_new_widgets_on_the_main_thread`). 6.9.3 은 창을 거둘 때
# 레이아웃의 빈 간격(`QSpacerItem`)을 감싼 객체에서 세그폴트로 죽는데, 시험 **도중** 자동 GC 가 어디서
# 도느냐에 달렸다 - 상관없는 코드가 늘기만 해도 CI 가 죽었다 살았다 했다 (2026-12-23, NEXT.md).
if os.environ.get("STORAGE_MANAGER_QT", "").lower() == "pyside6":
    gc.disable()


@pytest.fixture(autouse=True)
def _run_as_admin(monkeypatch):
    from smvwp import admin_user

    monkeypatch.setattr(admin_user, "current_user", lambda: "jioh")
    yield


@pytest.fixture(autouse=True)
def _free_new_widgets_on_the_main_thread():
    """시험이 만든 부모 없는 쪽(창)을 시험 끝에 주 스레드에서 거둔다.

    파이썬이 쥔 위젯은 순환 참조(람다가 self 를 쥠)라 가비지 수집이 거둘 때 C++ 쪽이 지워지는데, 그
    수집은 아무 스레드에서나 돈다 - 작업 스레드에서 돌면 위젯이 주 스레드 밖에서 지워져 그 Qt 타이머가
    주 스레드 목록에 매달리고, 리눅스 PySide6 는 뒤 시험의 `processEvents` 에서 세그폴트로 죽는다.
    2026-12-17 CI 의 세그폴트는 작업 스레드가 탭을 **쥐고** 있던 것이라 (`scan_tab._CronRead`) 이것만으로는
    막지 못했지만, 같은 길의 다른 갈래를 막는다. 새 부모 없는 위젯이 생긴 시험 뒤에만 거둔다 (시험 시간).

    람다 연결이 붙잡은 창은 GC 가 못 거두므로 지운다 (`support.drop_new_windows`). 그러지 않던 때에는 한 조각에 위젯이
    9,190개까지 쌓여, 꾸밈을 다시 입히는 시험 하나가 혼자면 0.3초인데 전체에서는 120초를 먹었다 (2027-01-02)."""

    before = top_level_windows()
    yield
    now = top_level_windows()
    if now is not None and now - (before or set()):
        gc.collect()
        drop_new_windows(before)


@pytest.fixture(autouse=True)
def _forget_gone_paths():
    """'없어짐' 기억(`path_check`)은 프로세스에 하나다. 주인을 찾다 없는 경로를 보면 거기 적는데
    (2026-12-18 - 지워진 줄을 구분), 시험은 없는 가짜 경로를 많이 쓴다 - 앞 시험이 본 것이 뒤 시험의 표를
    '없어짐' 으로 바꾸지 않게 시험마다 비운다."""

    from smvwp import path_check

    path_check.forget_all()
    yield


@pytest.fixture(autouse=True)
def _do_not_rest_for_locks(monkeypatch):
    """잠겨 못 끝낸 계정 · 갈래가 죽은 계정 · 경로가 안 보인 계정을 다시 재기 전의 쉼(60초 · 300초, 10분 · 30분, 15분 ·
    45분)을 시험에서는 두지 않는다 - 다시 재는 것은 그대로."""

    nightly = sys.modules.get("smvwp.nightly_scan")
    if nightly is not None:
        monkeypatch.setattr(nightly, "LOCK_ROUND_WAITS", (0.0, 0.0))
        monkeypatch.setattr(nightly, "DEATH_WAITS", (0.0, 0.0, 0.0))
        monkeypatch.setattr(nightly, "UNSEEN_WAITS", (0.0, 0.0, 0.0))
    yield
