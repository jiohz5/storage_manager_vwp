"""시험 전체에 걸리는 것.

관리자 (`smvwp.admin_user`, 2026-12-08) - 수집 · 스캔 · 설정 쓰기는 관리자 계정(처음 값 jioh)만
한다. 시험을 돌리는 계정(개발 PC, CI 의 runner)은 jioh 가 아니므로, 시험은 늘 관리자로 돈다.
관리자가 아닐 때를 보는 시험은 `admin_user.current_user` 를 다시 바꿔 끼운다
(`tests/test_admin_cron.py`).
"""

import pytest


@pytest.fixture(autouse=True)
def _run_as_admin(monkeypatch):
    from smvwp import admin_user

    monkeypatch.setattr(admin_user, "current_user", lambda: "jioh")
    yield
