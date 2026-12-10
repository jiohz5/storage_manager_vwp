"""`PyQt5.sip` 의 셋 - PySide6 이면 `shiboken6` 로 같은 일을 한다 (`smvwp.qt` 머리말).

- `isdeleted(obj)`: C++ 쪽 객체가 이미 지워졌나 (shiboken6 는 `isValid` 의 반대)
- `delete(obj)`: C++ 쪽 객체를 지금 지운다
- `unwrapinstance(obj)`: C++ 주소 (같은 창인지 견줄 때)
"""

from __future__ import annotations

from . import PYQT5, _require


def _sip():
    if _require() == PYQT5:
        from PyQt5 import sip  # type: ignore

        return sip
    return None


def isdeleted(obj) -> bool:
    sip = _sip()
    if sip is not None:
        return sip.isdeleted(obj)
    import shiboken6  # type: ignore

    return not shiboken6.isValid(obj)


def delete(obj) -> None:
    sip = _sip()
    if sip is not None:
        sip.delete(obj)
        return
    import shiboken6  # type: ignore

    shiboken6.delete(obj)


def unwrapinstance(obj) -> int:
    sip = _sip()
    if sip is not None:
        return sip.unwrapinstance(obj)
    import shiboken6  # type: ignore

    return shiboken6.getCppPointer(obj)[0]
