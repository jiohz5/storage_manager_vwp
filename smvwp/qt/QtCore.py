"""`PyQt5.QtCore` 또는 `PySide6.QtCore` - 고르는 법은 `smvwp.qt` 머리말."""

from . import attribute


def __getattr__(name):
    return attribute("QtCore", name)
