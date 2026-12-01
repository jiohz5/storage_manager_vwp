"""스캔이 도는 동안의 부하 한 줄과 판정 - 터미널·로그에 찍고, 낮 실행이 쉴지 정한다.

## 무엇을 보나

이 도구가 볼 수 있는 것은 **이 장비**와 **이 장비가 본 NFS** 뿐이다. 파일러의 CPU 나
디스크는 못 본다. 그래도 파일러가 버거워지면 그것이 이 장비에 먼저 드러나는 곳이 둘 있다:

- NFS 왕복 시간(rtt) - 파일러가 답을 늦게 주면 오른다. 낮에 사람들의 `ls`·빌드가 느려지는
  바로 그 값이다.
- 남의 프로세스가 D 상태(디스크·네트워크 대기)로 막힌 수 - 우리 때문에 남이 기다리는지.

그리고 이 장비 자체의 여유 - 남이 쓰는 CPU(우리 몫을 뺀 것)와 메모리.

## 판정 셋

- 여유: 문턱의 절반 아래.
- 주의: 절반을 넘었다 - 낮 실행은 그대로 돌되 줄에 까닭을 남긴다.
- 과부하: 문턱을 넘었다 - 낮 실행은 잦아들 때까지 쉰다 (`DayGate`). 밤 실행은 줄에만 남긴다.

문턱은 설정(`daytime_max_*`)이다. 밤에도 같은 문턱으로 판정을 찍는다 - 밤에 세게 돌 때
파일러가 어디까지 버티는지 보는 숫자가 된다.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

logger = logging.getLogger(__name__)

LEVEL_OK = "ok"
LEVEL_WATCH = "watch"
LEVEL_BUSY = "busy"

LEVEL_TEXT = {LEVEL_OK: "여유", LEVEL_WATCH: "주의", LEVEL_BUSY: "과부하"}

# 메모리는 설정으로 두지 않는다 - 90% 를 넘으면 누구에게나 위험하다.
MEMORY_BUSY_PERCENT = 90.0


@dataclass
class Verdict:
    level: str
    reasons: List[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return LEVEL_TEXT[self.level]


def _limits(settings) -> "tuple[float, float, float]":
    return (
        float(getattr(settings, "daytime_max_others_cpu_pct", 60)),
        float(getattr(settings, "daytime_max_blocked_others", 4)),
        float(getattr(settings, "daytime_max_nfs_rtt_ms", 20)),
    )


def slowest_rtt(sample) -> Optional[float]:
    """일이 있던 마운트 가운데 가장 느린 왕복 (ms)."""

    values = [m.avg_rtt_ms for m in getattr(sample, "mounts", []) or [] if m.avg_rtt_ms is not None]
    return max(values) if values else None


def judge(sample, settings) -> Verdict:
    """서버 표본 하나(`servermon.ServerSample`)를 셋 중 하나로."""

    cpu_limit, blocked_limit, rtt_limit = _limits(settings)
    checks = []
    others = sample.others_cpu_percent
    if others is not None:
        checks.append((others / cpu_limit, f"남 CPU {others:.0f}% (문턱 {cpu_limit:.0f}%)"))
    if sample.blocked_others is not None:
        checks.append((sample.blocked_others / max(blocked_limit, 0.5),
                       f"남 대기 {sample.blocked_others}개 (문턱 {blocked_limit:.0f})"))
    rtt = slowest_rtt(sample)
    if rtt is not None:
        checks.append((rtt / rtt_limit, f"NFS 왕복 {rtt:.1f}ms (문턱 {rtt_limit:.0f}ms)"))
    if sample.memory_used_percent is not None:
        checks.append((sample.memory_used_percent / MEMORY_BUSY_PERCENT,
                       f"메모리 {sample.memory_used_percent:.0f}%"))
    busy = [text for ratio, text in checks if ratio >= 1.0]
    if busy:
        return Verdict(LEVEL_BUSY, busy)
    watch = [text for ratio, text in checks if ratio >= 0.5]
    return Verdict(LEVEL_WATCH if watch else LEVEL_OK, watch)


def _count(value: float) -> str:
    if value >= 10000:
        return f"{value / 1000:.0f}k"
    if value >= 1000:
        return f"{value / 1000:.1f}k"
    return f"{value:.0f}"


def line(sample, verdict: Verdict, running: int = 0, done: int = 0, total: int = 0,
         mode: str = "") -> str:
    """터미널·로그에 찍는 한 줄. 사람이 `top`·`nfsiostat` 과 대조할 수 있는 숫자로."""

    parts = []
    head = f"[{mode}] " if mode else ""
    parts.append(f"{head}도는 묶음 {running} · 끝난 계정 {done}/{total}")
    cpus = sample.cpu_count or 0
    ours = sample.scan_cpu_percent
    if ours is not None:
        parts.append(f"우리 CPU {ours / 100:.1f}코어" + (f"/{cpus}" if cpus else ""))
    others = sample.others_cpu_percent
    if others is not None:
        wait = sample.cpu_iowait_percent
        parts.append(f"남 CPU {others:.0f}%" + (f" (iowait {wait:.0f}%)" if wait is not None else ""))
    if sample.load_avg_1m is not None:
        parts.append(f"load {sample.load_avg_1m:.1f}")
    parts.append(f"대기 남 {sample.blocked_others}·우리 {sample.blocked_ours}")
    if sample.memory_used_percent is not None:
        parts.append(f"메모리 {sample.memory_used_percent:.0f}%")
    mounts = sorted(getattr(sample, "mounts", []) or [], key=lambda m: -m.ops_per_second)
    if mounts:
        total_ops = sum(m.ops_per_second for m in mounts)
        rtt = slowest_rtt(sample)
        parts.append(f"NFS {_count(total_ops)} ops/s" + (f" 왕복 최대 {rtt:.1f}ms" if rtt is not None else ""))
        busiest = ", ".join(
            f"{m.mount_point} {_count(m.ops_per_second)}/s"
            + (f" {m.avg_rtt_ms:.1f}ms" if m.avg_rtt_ms is not None else "")
            for m in mounts[:3]
        )
        parts.append(busiest)
    text = " | ".join(parts) + f" | 판정 {verdict.text}"
    if verdict.reasons and verdict.level != LEVEL_OK:
        text += " (" + ", ".join(verdict.reasons) + ")"
    return text


class Watch:
    """서버 표본이 날 때마다 판정하고 한 줄을 찍고, 마지막 판정을 들고 있는다.

    `Recorder` 가 표본을 뜨는 스레드에서 부른다 (`on_server_sample`). 낮 실행의 쉬기
    (`DayGate`)는 여기 남은 마지막 판정을 읽는다."""

    def __init__(self, settings, progress: Optional[Callable[[], "tuple[int, int, int]"]] = None,
                 mode: str = "", emit: Optional[Callable[[str], None]] = None):
        self._settings = settings
        self._progress = progress or (lambda: (0, 0, 0))
        self._mode = mode
        self._emit = emit or logger.info
        self._lock = threading.Lock()
        self.last: Optional[Verdict] = None
        self.last_line: Optional[str] = None
        self.last_at: Optional[float] = None

    def __call__(self, sample) -> None:
        try:
            verdict = judge(sample, self._settings)
            running, done, total = self._progress()
            text = line(sample, verdict, running, done, total, self._mode)
        except Exception:  # 재는 쪽 때문에 스캔이 멈추면 안 된다
            logger.exception("부하 한 줄을 만들지 못했습니다")
            return
        with self._lock:
            self.last, self.last_line, self.last_at = verdict, text, time.monotonic()
        self._emit(text)

    def verdict(self) -> Optional[Verdict]:
        with self._lock:
            return self.last


class DayGate:
    """낮 실행이 다음 폴더로 가기 전에 묻는다 - 과부하면 잦아들 때까지 기다린다.

    쉬는 동안 하는 일은 없다 (판정은 `Watch` 가 1분마다 새로 낸다). 멈춤 요청·시간창이
    오면 바로 돌아온다. 오래 쉬어도 잃는 것은 없다 - 끝난 폴더는 이미 저장돼 있다."""

    POLL_SECONDS = 15.0

    def __init__(self, watch: Watch, should_stop: Callable[[], bool],
                 deadline_reached: Callable[[], bool], sleep=time.sleep):
        self._watch = watch
        self._should_stop = should_stop
        self._deadline = deadline_reached
        self._sleep = sleep
        self.paused_seconds = 0.0
        self.pauses = 0

    def wait(self) -> None:
        verdict = self._watch.verdict()
        if verdict is None or verdict.level != LEVEL_BUSY:
            return
        self.pauses += 1
        logger.info("낮 실행 쉼 - %s. 잦아들면 이어 갑니다", ", ".join(verdict.reasons))
        started = time.monotonic()
        while not (self._should_stop() or self._deadline()):
            verdict = self._watch.verdict()
            if verdict is None or verdict.level != LEVEL_BUSY:
                break
            self._sleep(self.POLL_SECONDS)
        waited = time.monotonic() - started
        self.paused_seconds += waited
        logger.info("낮 실행 다시 - %.0f초 쉬었습니다", waited)
