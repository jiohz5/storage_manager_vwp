"""UTF-8 이 아닌 이름 - DB 에 넣을 수 있는 글로, 그리고 도로 (Qt 없음).

리눅스의 파일 이름은 바이트다. 한글 윈도나 옛 EUC-KR 터미널에서 만든 이름(`\\xC7\\xD1`)은 UTF-8 이 아니어서 파이썬이
반쪽 글자(surrogateescape, U+DC80 ~ U+DCFF)로 들고 있는데, 그런 글은 SQLite 에 넣을 수 없다
(`UnicodeEncodeError`). 그런 폴더가 하나만 있어도 그 폴더를 넣다 계정이 섰고, 줄의 앞자리라 밤마다 같은 자리에서
섰다 (2026-12-26 점검 - 폴더 넷에 하나면 세 밤을 돌려도 바퀴가 끝나지 않았다).

- DB 에 넣을 때 바이트 하나를 사용자 정의 영역의 글자 하나로 (`stored`, U+EF80 ~ U+EFFF). 모든 연결이 저절로
  한다 (`sqlite_db` 가 `sqlite3.register_adapter` 로 건다) - 넣는 값도, 찾는 값도 같은 꼴이 된다.
- DB 에서 읽은 경로로 파일시스템을 볼 때는 도로 바이트로 (`real`). 이것을 빠뜨리면 '없는 폴더' 가 된다.

하나에 하나라 길이도 차례도 그대로다. 진짜 이름에 그 영역의 글자가 들어 있으면(아이콘 글꼴의 글자 등) 바이트로 되돌린
것이 없고 그대로가 있을 때 그대로를 쓴다."""

from __future__ import annotations

import os

_FIRST, _LAST = 0xDC80, 0xDCFF
_SHIFT = 0xEF80 - _FIRST
_TO_STORED = {code: code + _SHIFT for code in range(_FIRST, _LAST + 1)}
_TO_REAL = {stored: code for code, stored in _TO_STORED.items()}


def stored(text: str) -> str:
    """DB · JSON · 로그에 넣을 수 있는 글. 보통 이름은 그대로 (같은 객체)."""

    if text.isascii():
        return text
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        # 바이트가 아닌 반쪽 글자(짝 없는 UTF-16)는 되돌릴 바이트가 없다 - 물음표로라도 넣는다
        return text.translate(_TO_STORED).encode("utf-8", "replace").decode("utf-8")


def real(text: str) -> str:
    """파일시스템에 줄 이름 - `stored` 를 되돌린다. 보통 이름은 그대로 (같은 객체, 묻지도 않는다)."""

    if text.isascii():
        return text
    back = text.translate(_TO_REAL)
    if back == text:
        return text
    return text if os.path.lexists(text) and not os.path.lexists(back) else back
