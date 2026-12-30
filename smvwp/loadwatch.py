"""스캔이 도는 동안의 부하 한 줄과 판정 - 터미널·로그에 찍는다. 세기를 낮추고 멈추는 것은
`loadguard` (부하 안전장치) 가 하고, 묶음들이 그것을 듣는 차례는 여기 `VolumeGate` 다.

## 무엇을 보나

이 도구가 볼 수 있는 것은 **이 장비**와 **이 장비가 본 NFS** 뿐이다. 파일러의 CPU 나
디스크는 못 본다. 그래도 파일러가 버거워지면 그것이 이 장비에 먼저 드러나는 곳이 둘 있다:

- NFS 왕복 시간(rtt) - 파일러가 답을 늦게 주면 오른다. 낮에 사람들의 `ls`·빌드가 느려지는
  바로 그 값이다.
- 남의 프로세스가 D 상태(디스크·네트워크 대기)로 막힌 수 - 우리 때문에 남이 기다리는지.

그리고 이 장비 자체의 여유 - 남이 쓰는 CPU(우리 몫을 뺀 것)와 메모리.

## 판정 셋 (1분 줄)

- 여유: 문턱의 절반 아래.
- 주의: 절반을 넘었다 - 줄에 까닭을 남긴다.
- 과부하: 문턱을 넘었다.

문턱은 설정(`daytime_max_*`)이다. 밤 판정은 **우리가 남에게 주는 영향만** 본다 - NFS 왕복 ·
남 대기 · 메모리 (`judge(night=True)`). 밤의 남 CPU 는 남의 배치라 우리 탓이 아니어서
판정에서 빼고 줄에만 찍는다.

예전(2026-12-07 ~ 12-15)에는 이 1분 판정으로 낮은 폴더 사이에서 쉬고(`DayGate`), 밤은 3분 과부하면
동시 볼륨을 낮췄다(`NightGovernor`). 폴더 하나가 5 · 15분이라 그만큼 늦게 들었고, 판정도 부하 시험과
달리 고정 문턱(왕복 20ms)이라 바탕 0.6ms 인 파일러에서는 거의 걸리지 않았다 - 이제 `loadguard` 가
10초마다 부하 시험과 같은 기준으로 재고, 순회 스레드가 1초 안에 선다 (2026-12-16).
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
MEMORY_REASON = "메모리"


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


def judge(sample, settings, night: bool = False) -> Verdict:
    """서버 표본 하나(`servermon.ServerSample`)를 셋 중 하나로. `night` 면 남 CPU 는 빼고."""

    cpu_limit, blocked_limit, rtt_limit = _limits(settings)
    checks = []
    others = sample.others_cpu_percent
    if others is not None and not night:
        checks.append((others / cpu_limit, f"남 CPU {others:.0f}% (문턱 {cpu_limit:.0f}%)"))
    if sample.blocked_others is not None:
        checks.append((sample.blocked_others / max(blocked_limit, 0.5),
                       f"남 대기 {sample.blocked_others}개 (문턱 {blocked_limit:.0f})"))
    rtt = slowest_rtt(sample)
    if rtt is not None:
        checks.append((rtt / rtt_limit, f"NFS 왕복 {rtt:.1f}ms (문턱 {rtt_limit:.0f}ms)"))
    if sample.memory_used_percent is not None:
        checks.append((sample.memory_used_percent / MEMORY_BUSY_PERCENT,
                       f"{MEMORY_REASON} {sample.memory_used_percent:.0f}%"))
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

    `Recorder` 가 표본을 뜨는 스레드에서 부른다 (`on_server_sample`). 진행 보기가 마지막 판정을 싣는다."""

    def __init__(self, settings, progress: Optional[Callable[[], "tuple[int, int, int]"]] = None,
                 mode: str = "", emit: Optional[Callable[[str], None]] = None,
                 night: bool = False, note: Optional[Callable[[], str]] = None):
        self._settings = settings
        self._progress = progress or (lambda: (0, 0, 0))
        self._mode = mode
        self._emit = emit or logger.info
        self._night = night
        self._note = note   # 줄 끝에 덧붙일 말 (안전장치가 낮췄으면 `안전장치 4x8/7x8`)
        self._lock = threading.Lock()
        self.last: Optional[Verdict] = None
        self.last_line: Optional[str] = None
        self.last_at: Optional[float] = None

    def __call__(self, sample) -> None:
        try:
            verdict = judge(sample, self._settings, night=self._night)
            running, done, total = self._progress()
            text = line(sample, verdict, running, done, total, self._mode)
            extra = self._note() if self._note is not None else ""
            if extra:
                text += f" | {extra}"
        except Exception:  # 재는 쪽 때문에 스캔이 멈추면 안 된다
            logger.exception("부하 한 줄을 만들지 못했습니다")
            return
        with self._lock:
            self.last, self.last_line, self.last_at = verdict, text, time.monotonic()
        self._emit(text)

    def verdict(self) -> Optional[Verdict]:
        with self._lock:
            return self.last


# `VolumeGate.permit` 이 '그만 걸어라' 로 내는 값 (`walker.HOLD_GIVE_UP` 과 같다 - 서로 부르지 않게 따로).
GIVE_UP = -1
# 스레드 수를 따로 정하지 않았을 때 `permit` 이 내는 값 - 순회 스레드 수보다 크면 된다.
ALL_THREADS = 1 << 16


class VolumeGate:
    """계정 하나를 맡은 갈래가 지금 일해도 되나 - 부하 안전장치(`loadguard`)가 정한 허용 수를 듣는다.

    갈래마다 자리(`turns[lane]`)에 **지금 맡은 계정의 차례**를 적어 둔다 (1부터, 0 은 빈 갈래). 허용 수
    (`allowed`)보다 갈래가 많으면 차례가 앞선 계정의 갈래부터 일하고 나머지는 그 자리에 선다. 앞선 계정이
    끝나 자리를 비우면 다음 차례가 이어 받는다. 갈래 안의 순회 스레드들은 자리 하나를 함께 쓰고, 그 가운데
    몇이 일할지는 `threads` 다.

    예전(판 .16.1 ~ .23.3)에는 '일하는 수' 하나를 잠금으로 지키며 먼저 잡는 쪽이 임자였다. 갈래가 줄면 어느
    계정이 이어 도는지는 우연이었고, 차례를 쥔 자식 프로세스가 죽으면 그 수가 줄지 않아 - 새로 띄운 갈래가
    아침까지 차례를 못 받았다 (2026-12-24). 이제 자리는 갈래마다 하나라 죽은 갈래의 것은 부모가 비운다
    (`nightly_scan._Throttle.clear`), 저마다 제 자리만 써서 잠금도 없다.

    두 곳에서 묻는다 - 폴더로 가기 전 (`wait`, 차례가 올 때까지 잔다) 과 걷는 중 (`permit`, 순회가
    1초마다 - 차례를 잃었으면 읽던 자리에서 선다). 예전에는 앞의 것뿐이라 폴더 하나(최대 15분)를 다
    걷고서야 들었다.

    `allowed` · `threads` 는 `.value` 가 있는 것 (프로세스끼리는 `multiprocessing.Value`), `turns` 는 갈래마다
    한 칸인 목록 (프로세스끼리는 `multiprocessing.Array`). 쉬는 동안 멈춤 요청 · 시간창이 오면 바로 돌아온다."""

    POLL_SECONDS = 5.0

    def __init__(self, name: str, allowed, turns, lane: int, turn: int, should_stop: Callable[[], bool],
                 deadline_reached: Callable[[], bool], sleep=time.sleep, threads=None):
        self._name = name
        self._allowed = allowed
        self._turns = turns
        self._lane = int(lane)
        self._turn = max(1, int(turn))
        self._threads = threads
        self._should_stop = should_stop
        self._deadline = deadline_reached
        self._sleep = sleep
        self._local = threading.Lock()
        self._since: Optional[float] = None
        self.pauses = 0
        self.paused_seconds = 0.0
        turns[self._lane] = self._turn

    def _may_work(self) -> bool:
        """이 갈래보다 차례가 앞선 갈래가 허용 수보다 적은가."""

        allowed = int(self._allowed.value)
        if allowed <= 0:
            return False
        mine = (self._turn, self._lane)
        ahead = sum(1 for lane, turn in enumerate(self._turns)
                    if turn > 0 and lane != self._lane and (turn, lane) < mine)
        return ahead < allowed

    def paused(self) -> float:
        """이 갈래가 지금까지 선 시간 (초) - 아직 서 있으면 지금까지."""

        with self._local:
            since = self._since
            return self.paused_seconds + (time.monotonic() - since if since is not None else 0.0)

    def _resumed(self) -> None:
        if self._since is not None:
            waited = time.monotonic() - self._since
            self.paused_seconds += waited
            self._since = None
            logger.info("%s 다시 - %.0f초 쉬었습니다", self._name, waited)

    def _paused(self, where: str = "") -> None:
        if self._since is None:
            self._since = time.monotonic()
            self.pauses += 1
            logger.info("%s 쉼 - 부하 안전장치로 동시 %d갈래만%s", self._name, self._allowed.value, where)

    def wait(self) -> None:
        with self._local:
            if self._may_work():
                self._resumed()
                return
            self._paused()
        while not (self._should_stop() or self._deadline()):
            self._sleep(self.POLL_SECONDS)
            with self._local:
                if self._may_work():
                    self._resumed()
                    return

    def permit(self) -> int:
        """걷는 중에 (`walker` 의 `hold`, 1초마다) - 이 갈래의 순회 스레드 몇이 일해도 되나.

        차례를 잃었으면 0 (모두 그 자리에 선다). 선 채로 시간창이 끝났으면 `GIVE_UP` - 일하던
        갈래는 예전처럼 읽던 폴더를 마저 걷는다 (시간창 끝은 폴더 사이에서 듣는다). 공유 값만 본다."""

        with self._local:
            working = self._may_work()
            if working:
                self._resumed()
            else:
                self._paused(" (걷던 자리에서)")
        if not working:
            return GIVE_UP if self._deadline() else 0
        if self._threads is None:
            return ALL_THREADS
        return max(1, int(self._threads.value))

    def release(self) -> None:
        """계정이 끝났다 - 자리를 비운다 (기다리던 갈래가 잇는다)."""

        self._turns[self._lane] = 0
