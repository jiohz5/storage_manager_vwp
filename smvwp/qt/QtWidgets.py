"""`PyQt5.QtWidgets` 또는 `PySide6.QtWidgets` - 고르는 법은 `smvwp.qt` 머리말."""

from . import attribute


def __getattr__(name):
    return attribute("QtWidgets", name)
