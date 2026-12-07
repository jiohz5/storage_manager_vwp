"""화면 스레드가 멈춘 때와 자리를 남긴다 - "버튼 사이가 버벅인다" 를 실기에서 짚으려고.

## 왜

창이 굳는 까닭은 늘 같았다 - 화면 스레드에서 NFS 위 DB 나 파일을 읽었다. 그런데 어디서
읽었는지는 사람이 "멈춘다" 고 말해 준 뒤에 코드를 뒤져서야 알았다. 이것은 멈춘 동안의
화면 스레드 스택을 떠서 로그에 남긴다. `smvwp_cli.py diagnose` 가 모아 요약에 낸다.

## 어떻게

- 화면 스레드의 타이머가 `BEAT_MS` 마다 '살아 있다' 를 찍는다.
- 따로 도는 스레드가 그것을 지켜보다 `STALL_SECONDS` 넘게 안 찍히면, 다시 찍힐 때까지
  `CHECK_SECONDS` 마다 화면 스레드 스택(`sys._current_frames`)에서 이 도구의 줄을 떠 둔다.
  다시 찍히면 멈춘 길이와 **가장 오래 머문 자리**로 WARNING 한 줄:
  ``화면 멈춤 2.3초 - scan_tab.py:512 _on_scan_status_ready < ...``
- 창이 뜨기까지, 홈·상세 스캔 첫 데이터까지 걸린 시간도 한 번씩 남긴다 (`mark`).

## 한 번만 뜨면 틀린 자리를 댄다 (2026-12-07)

실기에서 `화면 멈춤 41.8초 - load_dialog.py:193 _build_ui` 가 났다. 그 줄은 콤보 상자를
붙이는 것뿐이다. 예전에는 멈춘 **첫 순간** 스택만 떴기 때문에, 41초 가운데 1초 무렵의
자리일 뿐 나머지 40초를 어디서 보냈는지는 몰랐다. 이제는 멈춘 동안 계속 떠서 가장 많이
잡힌 자리를 대고, 처음 자리가 다르면 `| 표본 160개 중 150개 · 처음 …` 으로 곁들인다.

그리고 둘을 더 남긴다 (`| …` 뒤에).

- 오래 멈추면(`OTHERS_AFTER_SECONDS`) 다른 스레드가 그때 하던 일 - 화면 스레드가 그들의
  잠금이나 GIL 을 기다렸을 수 있다 (같은 분에 사용 기록 스레드가 쓰기 잠금을 16초 쥐었다).
- 지켜보는 스레드 자신도 늦게 깼으면 화면만이 아니라 **프로세스가 통째로** 멈춘 것이다
  (누가 GIL 을 놓지 않았거나, 스왑·NFS 에서 코드를 다시 읽거나). 그때는 말머리 뒤에
  `(프로세스 전체 40.9초)` 를 붙인다 - 우리 화면 코드를 고칠 일이 아니라는 뜻이다.
  그때는 짧게 멈췄어도 다른 스레드를 뜬다 (`FROZEN_OTHERS_SECONDS`) - GIL 을 쥔 쪽이 거기
  있을 수 있다 (2026-12-07 실기: `(프로세스 전체 1.2초)` 가 여러 번, 다른 일은 비어 있었다).

가장 오래 머문 자리는 오류 코드에도 다섯 글자로 붙는다 (`feedback.SITES_KEY`) - 터미널의
`[SM W-…]` 만 넘겨받아도 `fb` 가 그 자리를 푼다. 다른 스레드를 떴으면 그 첫 자리가 다음
다섯 글자다.

지켜보는 스레드는 0.25초마다 시각 하나를 볼 뿐이라 부담이 없다. 멈춘 동안에만 스택을 뜬다.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

BEAT_MS = 200
STALL_SECONDS = 1.0
CHECK_SECONDS = 0.25
# 로그 줄에 남길 이 도구의 스택 줄 수 (안쪽부터).
FRAMES_KEPT = 5
# 이만큼 넘게 멈추면 다른 스레드가 하던 일도 한 번 떠 둔다.
OTHERS_AFTER_SECONDS = 3.0
OTHERS_KEPT = 3
# 지켜보는 스레드가 이만큼 늦게 깼으면(프로세스가 통째로 멈춤) 짧은 멈춤이어도 떠 둔다.
FROZEN_OTHERS_SECONDS = 0.5
# 지켜보는 스레드가 멈춘 시간의 이만큼 넘게 못 깼으면 프로세스가 통째로 멈춘 것.
FROZEN_SHARE = 0.5
# 기다리기만 하는 스레드 (큐·잠금·이벤트 대기) - '다른 일' 에서 뺀다.
_IDLE_FILES = ("threading.py", "queue.py", "selectors.py", "socketserver.py")

# diagnose 가 로그에서 찾는 말머리.
STALL_PREFIX = "화면 멈춤 "
STARTUP_PREFIX = "창 시작 뒤 "
# 프로세스가 통째로 멈췄을 때 초 뒤에 붙는 말 (`field_check._gui_speed` 가 센다).
FROZEN_MARK = "프로세스 전체"

_PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_started_at: Optional[float] = None
_marked: set = set()


def started(at: Optional[float] = None) -> None:
    """창을 띄우기 시작한 때 (`smvwp_cli.py gui` 가 맨 먼저 부른다)."""

    global _started_at
    _started_at = time.monotonic() if at is None else at
    _marked.clear()


def mark(what: str) -> Optional[float]:
    """창 시작 뒤 `what` 까지 걸린 시간을 **한 번만** 남긴다. 시작을 모르면 아무것도 안 한다."""

    if _started_at is None or what in _marked:
        return None
    _marked.add(what)
    seconds = time.monotonic() - _started_at
    logger.info("%s%s까지 %.1f초", STARTUP_PREFIX, what, seconds)
    return seconds


def _ours(frame) -> bool:
    return os.path.abspath(frame.f_code.co_filename).startswith(_PACKAGE_DIR)


def where(frame) -> str:
    """스택에서 이 도구의 줄만, 안쪽부터 `파일:줄 함수 < ...`."""

    parts: List[str] = []
    while frame is not None and len(parts) < FRAMES_KEPT:
        code = frame.f_code
        if _ours(frame):
            parts.append(f"{os.path.basename(code.co_filename)}:{frame.f_lineno} {code.co_name}")
        frame = frame.f_back
    return " < ".join(parts) or "(이 도구 밖 - Qt 안쪽)"


def innermost(frame) -> Optional[Tuple[str, int]]:
    """이 도구의 가장 안쪽 줄 `(파일 경로, 줄)` - 오류 코드의 다섯 글자가 된다."""

    while frame is not None:
        if _ours(frame):
            return frame.f_code.co_filename, frame.f_lineno
        frame = frame.f_back
    return None


def others(skip: Sequence[int], frames: Optional[Dict[int, object]] = None,
           sites: Optional[list] = None) -> List[str]:
    """다른 스레드가 지금 하는 일 `이름 파일:줄 함수` - 기다리기만 하는 스레드는 뺀다.
    `sites` 를 주면 그 가장 안쪽 자리 `(파일 경로, 줄)` 를 차례로 담는다 (오류 코드용)."""

    frames = sys._current_frames() if frames is None else frames
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    found = []
    for ident, frame in frames.items():
        if ident in skip or frame is None:
            continue
        if os.path.basename(frame.f_code.co_filename) in _IDLE_FILES:
            continue   # 맨 안쪽이 대기 - 일하는 중이 아니다
        at = where(frame)
        if at.startswith("("):
            continue
        found.append(f"{names.get(ident, ident)} {at.split(' < ', 1)[0]}")
        if sites is not None:
            sites.append(innermost(frame))
        if len(found) >= OTHERS_KEPT:
            break
    return found


class _Stuck:
    """멈춘 동안 화면 스레드를 여러 번 떠 본 것."""

    def __init__(self, since: float):
        self.since = since
        self.first: Optional[str] = None
        self.counts: Counter = Counter()
        self.samples = 0
        self.sites: Dict[str, Optional[Tuple[str, int]]] = {}
        self.others: Optional[List[str]] = None
        self.other_sites: List[Optional[Tuple[str, int]]] = []
        self.frozen = 0.0   # 지켜보는 스레드가 가장 늦게 깬 틈 (초)

    def sample(self, frame) -> None:
        at = where(frame)
        if self.first is None:
            self.first = at
        self.counts[at] += 1
        self.samples += 1
        if at not in self.sites:
            self.sites[at] = innermost(frame)

    def heaviest(self) -> Tuple[str, int]:
        return self.counts.most_common(1)[0] if self.counts else ("(이 도구 밖 - Qt 안쪽)", 0)


class StallWatch:
    """화면 스레드에서 만든다 (`start`). 창을 닫을 때 `stop`."""

    def __init__(self, stall_seconds: float = STALL_SECONDS, check_seconds: float = CHECK_SECONDS):
        self.stall_seconds = stall_seconds
        self.check_seconds = check_seconds
        self._beat = time.monotonic()
        self._gui_thread = threading.get_ident()
        self._stop = threading.Event()
        self._timer = None
        self._thread: Optional[threading.Thread] = None
        self.stalls: List[tuple] = []   # (초, 자리) - 시험과 진단용

    def beat(self) -> None:
        self._beat = time.monotonic()

    def start(self, parent=None) -> "StallWatch":
        from PyQt5.QtCore import QTimer

        self._timer = QTimer(parent)
        self._timer.timeout.connect(self.beat)
        self._timer.start(BEAT_MS)
        self.beat()
        self._thread = threading.Thread(target=self._watch, name="smvwp-stall-watch", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._timer is not None:
            self._timer.stop()

    def _watch(self) -> None:
        stuck: Optional[_Stuck] = None
        last = time.monotonic()
        while not self._stop.wait(self.check_seconds):
            now = time.monotonic()
            # 이 스레드가 늦게 깬 만큼 - 크면 프로세스가 통째로 멈췄던 것이다.
            late = now - last - self.check_seconds
            last = now
            quiet = now - self._beat
            if quiet > self.stall_seconds:
                if stuck is None:
                    stuck = _Stuck(self._beat)
                stuck.frozen = max(stuck.frozen, late)
                stuck.sample(sys._current_frames().get(self._gui_thread))
                if stuck.others is None and (quiet >= OTHERS_AFTER_SECONDS
                                             or late >= FROZEN_OTHERS_SECONDS):
                    stuck.others = others((self._gui_thread, threading.get_ident()),
                                          sites=stuck.other_sites)
            elif stuck is not None:
                self.report_stuck(self._beat - stuck.since, stuck)
                stuck = None

    def report_stuck(self, seconds: float, stuck: _Stuck) -> None:
        """여러 번 뜬 것을 한 줄로 - 가장 오래 머문 자리, 처음 자리, 다른 스레드, 통째로 멈춤."""

        at, hits = stuck.heaviest()
        notes = []
        if stuck.samples > 1 and stuck.first != at:
            notes.append(f"표본 {stuck.samples}개 중 {hits}개 · 처음 {stuck.first}")
        if stuck.others:
            notes.append("다른 일: " + " / ".join(stuck.others))
        frozen = stuck.frozen if stuck.frozen >= FROZEN_SHARE * seconds else 0.0
        other = next((site for site in stuck.other_sites if site), None)
        self.report(seconds, at, notes=notes, frozen=frozen, site=stuck.sites.get(at),
                    other_site=other)

    def report(self, seconds: float, at: str, notes: Sequence[str] = (), frozen: float = 0.0,
               site: Optional[Tuple[str, int]] = None,
               other_site: Optional[Tuple[str, int]] = None) -> None:
        self.stalls.append((seconds, at))
        tail = "".join(f" | {note}" for note in notes)
        # 오류 보고가 '느림' 으로 따로 센다 (`feedback.SLOW_KEY`). 가장 오래 머문 자리와
        # 다른 스레드의 첫 자리는 오류 코드에 다섯 글자로 붙는다 (`feedback.SITES_KEY`).
        extra = {"smvwp_slow": True,
                 "smvwp_sites": [place for place in (site, other_site) if place]}
        if frozen:
            logger.warning("%s%.1f초 (%s %.1f초) - %s%s", STALL_PREFIX, seconds, FROZEN_MARK,
                           frozen, at, tail, extra=extra)
        else:
            logger.warning("%s%.1f초 - %s%s", STALL_PREFIX, seconds, at, tail, extra=extra)
