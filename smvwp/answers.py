"""답 없는 저장소를 끝없이 기다리지 않고 묻는다 (Qt 없음) - 2026-12-26.

NFS 를 hard 로 마운트한 장비에서 파일서버(또는 그 볼륨)가 답이 없으면 `stat` · `realpath` · `scandir` 는
돌아오지 않는다. 시간 제한이 없는 부름이라 부른 스레드가 거기 선다. 재는 것은 갈래마다 따로라 그 갈래만
서지만, 시작할 때 모든 계정의 경로를 한 번씩 묻는 자리(볼륨 나누기 · 설정 읽기)에서는 볼륨 하나가 밤 전체를
세웠다.

부르는 일을 따로 스레드에 맡기고 정한 시간만 기다린다. 안 돌아온 스레드는 두고 간다 (daemon - 파일서버가
돌아오면 그때 끝나고, 프로세스가 끝나면 함께 끝난다)."""

from __future__ import annotations

import errno
import os
import threading
from typing import Callable, TypeVar

T = TypeVar("T")

# 답은 하는 저장소에서 폴더 하나의 목록을 다 읽기까지의 한도 (초) - `listed`.
LIST_SECONDS = 1800.0


class NoAnswer(OSError):
    """정한 시간 안에 답이 없었다. `OSError` 라 '못 읽었다' 를 받는 자리에서 함께 받는다."""

    def __init__(self, seconds: float, what: str = ""):
        super().__init__(errno.ETIMEDOUT, f"{seconds:g}초 안에 저장소가 답하지 않았습니다" + (f": {what}" if what else ""))


def within(seconds: float, call: Callable[[], T], what: str = "") -> T:
    """`call()` 의 값 (예외도 그대로). `seconds` 안에 안 돌아오면 `NoAnswer`."""

    box: dict = {}
    done = threading.Event()

    def work() -> None:
        try:
            box["value"] = call()
        except BaseException as exc:
            box["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=work, name="smvwp-ask", daemon=True)
    try:
        thread.start()
    except RuntimeError:      # 스레드를 더 못 띄운다 - 그냥 묻는다
        return call()
    if not done.wait(seconds):
        raise NoAnswer(seconds, what)
    if "error" in box:
        raise box["error"]
    return box["value"]


def listed(path: str, call: Callable[[], T], seconds: float) -> T:
    """폴더 `path` 의 목록을 다 읽는 `call()` - **첫 답**만 `seconds` 안에, 다 읽기는 `LIST_SECONDS` 까지.

    바로 아래에 파일이 수십만 개인 폴더는 다 읽는 데 몇 분이 걸린다. 느린 것을 답 없는 것으로 보면 멀쩡한 계정이 밤마다
    '볼 수 없음' 이 된다."""

    def first() -> None:
        try:
            with os.scandir(path) as entries:
                next(entries, None)
        except OSError:
            pass      # 없거나 못 여는 것은 `call` 이 가린다

    within(seconds, first, path)
    return within(LIST_SECONDS, call, path)
