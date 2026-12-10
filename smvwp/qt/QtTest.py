"""`PyQt5.QtTest` 또는 `PySide6.QtTest` - 고르는 법은 `smvwp.qt` 머리말."""

from . import attribute


def __getattr__(name):
    return attribute("QtTest", name)
