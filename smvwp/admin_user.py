"""누가 바꿀 수 있나 - 관리자 계정 (2026-12-08 사용자 결정: 관리자 VWP id 는 `jioh`).

cron 등록, 수집 · 상세 스캔 · 업데이트 준비, 설정 바꾸기는 **관리자만** 한다. 다른 계정은 창을
보기 전용으로 띄우고(`smvwp_cli.gui_start`), 바꾸는 명령은 까닭을 말하고 멈춘다
(`smvwp_cli.require_admin`). 관리자는 설정의 `admin_users` (쉼표나 빈칸으로 여럿) - 처음 값은
`DEFAULT_ADMINS`. 비워 두면 처음 값으로 돌아간다 (실수로 비워 아무나 바꾸게 되지 않게).

이것은 정한 약속을 도구가 지키게 하는 문이다. 마지막 문은 데이터 폴더의 파일 권한이다 - 다른
계정이 쓸 수 있게 열어 두면(777) 파일을 직접 고치는 것까지 막지는 못한다.

## 지금 계정

`pwd.getpwuid(os.geteuid())` - 로그인한 OS 계정 (VWP 로 들어온 계정이 곧 이것이다).
`$USER` 같은 환경변수는 `setenv USER jioh` 한 줄로 바뀌므로 먼저 보지 않는다. 윈도(개발 PC)는
`getpass` 로 물러선다.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Iterable, List, Optional

# 처음 값 - 설정에 `admin_users` 가 없거나 비었을 때.
DEFAULT_ADMINS = "jioh"


class NotAdminError(Exception):
    """관리자만 하는 일을 다른 계정이 하려 했다."""


def current_user() -> str:
    """지금 이 프로세스의 OS 계정 이름. 못 알아내면 빈 문자열."""

    try:
        import pwd

        return pwd.getpwuid(os.geteuid()).pw_name
    except Exception:
        try:
            import getpass

            return getpass.getuser()
        except Exception:  # pragma: no cover - 환경변수가 전혀 없는 경우
            return ""


def parse(text) -> List[str]:
    """`"jioh, kim lee"` -> `["jioh", "kim", "lee"]` - 겹치는 이름은 한 번만."""

    if isinstance(text, (list, tuple)):
        text = " ".join(str(part) for part in text)
    names: List[str] = []
    for word in re.split(r"[\s,]+", str(text or "")):
        if word and word.lower() not in {name.lower() for name in names}:
            names.append(word)
    return names


def admins_of(settings) -> List[str]:
    """설정의 관리자 - 비었으면 처음 값."""

    return parse(getattr(settings, "admin_users", "")) or parse(DEFAULT_ADMINS)


def admins_in(data_dir: Path) -> List[str]:
    """설정 파일을 **쓰지 않고** 읽은 관리자. 설정이 없거나 깨졌으면 처음 값.

    수집 · 스캔은 `load_config` 앞에서 이것으로 막는다 - `load_config` 는 고칠 것이 있으면
    파일을 다시 쓰기 때문이다."""

    from .config import config_file

    try:
        raw = json.loads(config_file(Path(data_dir)).read_text(encoding="utf-8"))
        value = (raw.get("settings") or {}).get("admin_users", "")
    except (OSError, ValueError, AttributeError):
        value = ""
    return parse(value) or parse(DEFAULT_ADMINS)


def is_admin(admins: Iterable[str], user: Optional[str] = None) -> bool:
    user = current_user() if user is None else user
    return bool(user) and user.lower() in {name.lower() for name in admins}


def label(admins: Iterable[str]) -> str:
    return ", ".join(admins)


def refusal(what: str, admins: Iterable[str], user: Optional[str] = None) -> str:
    """`what` 은 '수집을 돌릴' 처럼 - "관리자(jioh)만 수집을 돌릴 수 있습니다 - 지금 계정: kim"."""

    user = current_user() if user is None else user
    return (f"관리자({label(admins)})만 {what} 수 있습니다 - 지금 계정: {user or '알 수 없음'}. "
            "보기는 창(보기 전용)과 status · diagnose 로 할 수 있습니다")


def require(data_dir: Path, what: str) -> None:
    """관리자가 아니면 `NotAdminError` (말은 `refusal`)."""

    admins = admins_in(data_dir)
    if not is_admin(admins):
        raise NotAdminError(refusal(what, admins))
