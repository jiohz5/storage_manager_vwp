"""부하 안전장치 - 스캔이 도는 동안 10초마다 재고, 남이 느끼는 부하를 올렸으면 바로 멈춘다 (2026-12-16).

사용자 "현재의 부하판단에 잘못 걸었다 싶으면 즉시 안전장치 발동해서 중지하거나, 중지해 놓고 모니터링 후
더 낮은 부하를 걸고 보고 체계까지 이어질 수 있나". 예전 장치(`loadwatch` 의 `DayGate` · `NightGovernor`)는
1분 표본 · 고정 문턱(NFS 왕복 20ms)이라 바탕이 0.6ms 인 파일러에서는 거의 걸리지 않았고, 폴더 사이에서만
들어 폴더 하나(낮 5분 · 밤 15분)를 다 걷고서야 섰다.

## 흐름

1. 걸기 - `GUARD_SECONDS` 마다 한 벌 (`loadtest.Meter` - 부하 시험과 같은 것: 계정 마운트의 메타데이터
   op 왕복 · 이 장비 안 NFS 줄 · 남 D 대기 · 메모리 · 남 CPU). 부하 시험과 같은 기준으로 쉴 때와 견준다:
   r 왕복이 쉴 때의 2배 · +1ms 넘게 (또는 설정 문턱의 절반 넘게), q 줄이 2배 · +1ms 넘게, d 남 D 대기가
   1 넘게 늘어남, m 메모리 90% 넘음, o (낮만) 남 CPU 가 설정 문턱을 넘음.
2. `BRAKE_SAMPLES` 벌 잇달아 걸리면 **바로 멈춘다** - 모든 묶음의 순회 스레드가 1초 안에 읽던 자리에서
   선다 (`walker` 의 `hold`, `loadwatch.VolumeGate.permit`). 읽던 폴더는 버리지 않는다. 메모리는 한 벌로.
3. 지켜보기 - 우리 없이 1분 (`MONITOR_SAMPLES`, 첫 벌은 멈추는 중이라 버림).
   - 우리 없이도 무거우면 (설정 문턱을 넘음) 남의 부하다 - 잦아들 때까지 계속 쉰다.
   - 우리 없이 가볍고 걸 때가 쉴 때보다 올랐으면 우리 탓 - **한 단계 낮춰** 다시 건다
     (7x8 -> 4x8 -> 2x8 -> 1x8 -> 1x4 -> 1x2 -> 1x1, `ladder`). 메모리면 바로 한 갈래로.
   - 걸 때와 쉴 때가 같으면 남의 부하가 잠깐 오른 것 - 같은 세기로 다시 건다.
   이 1분이 새 '쉴 때' 다.
4. 되돌리기 - `UP_SAMPLES` (15분) 내내 걸린 것이 없으면 한 단계 되돌린다 (2026-12-07 사용자 결정 '한 단계씩
   낮추고 되돌림'). 같은 세기에서 `CAP_TRIPS` 번 낮췄으면 이 실행에서는 그 세기로 다시 올리지 않는다.
5. 알리기 - 경고 한 줄 (터미널 `[SM W-…]`), 기록 파일 `logs/loadguard-<장비>.jsonl` (`Journal`), 진행 보기의
   알약 (`board`), 실행 끝 요약 줄, 오류 보고의 한 줄 끝 `G…` 와 '자세히 복사', 세기 창, 진단 코드 Q.

부하 시험과 견줄 '쉴 때' 는 스캔을 걸기 전 `BASE_SECONDS` 동안 잰 것이다. 그때 계정 마운트에 op 가 거의
없어 왕복을 못 쟀으면 마지막 부하 시험의 바탕을 쓴다 (`fallback_reference`).
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import loadtest

logger = logging.getLogger(__name__)

# 몇 초마다 재나 - `procstat.snapshot` (모든 /proc/<pid>/stat) 과 mountstats 를 읽는다.
GUARD_SECONDS = 10.0
# 스캔을 걸기 전에 '쉴 때' 를 재는 시간.
BASE_SECONDS = 10.0
# 이만큼 잇달아 걸리면 멈춘다 (10초마다 - 30초). 한 벌로 멈추면 남의 `ls` 하나에도 선다.
BRAKE_SAMPLES = 3
# 멈춘 뒤 우리 없이 잴 벌 수 (1분). 그 앞 `SETTLE_SAMPLES` 벌은 서는 중이라 버린다.
MONITOR_SAMPLES = 6
SETTLE_SAMPLES = 1
# 이만큼 (15분) 걸린 것이 없으면 한 단계 되돌린다.
UP_SAMPLES = 90
# 같은 세기에서 이만큼 낮췄으면 이 실행에서는 그 세기로 다시 올리지 않는다 (오르내림 막기).
CAP_TRIPS = 2
# 한 벌의 왕복 · 줄을 믿을 op 수 (op 두 개 중 하나가 30초 걸린 벌 하나로 서지 않게), 1분 바탕은 그보다 많이.
MIN_OPS = loadtest.BRAKE_MIN_OPS
QUIET_MIN_OPS = loadtest.QUIET_MIN_OPS

STATE_RUN = "run"
STATE_HOLD = "hold"     # 멈추고 지켜보는 중
STATE_WAIT = "wait"     # 우리 없이도 무거워 잦아들기를 기다리는 중

KIND_HOLD = "hold"      # 멈춤
KIND_DOWN = "down"      # 한 단계 (또는 메모리로 한 갈래까지) 낮춰 다시 걸었다
KIND_SAME = "same"      # 남의 부하였다 - 같은 세기로 다시
KIND_WAIT = "wait"      # 우리 없이도 무거워 더 쉰다
KIND_UP = "up"          # 15분 여유 - 한 단계 되돌림
KIND_CAP = "cap"        # 두 번 낮춘 세기라 되돌리지 않는다
KIND_NAMES = {KIND_HOLD: "멈춤", KIND_DOWN: "낮춤", KIND_SAME: "같은 세기로 다시", KIND_WAIT: "남의 부하로 쉼",
              KIND_UP: "되돌림", KIND_CAP: "되돌리지 않음"}

# 로그 머리말 - 진단(`field_check`)이 옛 로그에서도 센다.
HOLD_PREFIX = "부하 안전장치 멈춤 - "
DOWN_PREFIX = "부하 안전장치 낮춤 - "
UP_PREFIX = "부하 안전장치 되돌림 - "

LETTERS = (
    ("r", "NFS 왕복이 쉴 때의 2배 · +1ms 넘게 (또는 설정 문턱의 절반 넘게)"),
    ("q", "이 장비 안 NFS 줄이 쉴 때의 2배 · +1ms 넘게"),
    ("d", "남의 프로세스가 D 상태로 더 기다림"),
    ("m", "메모리 90% 넘음"),
    ("o", "남 CPU 가 낮 문턱을 넘음 (낮만)"),
)
LETTER_NAMES = dict(LETTERS)

MODE_NAMES = {"day": "낮", "night": "밤", "weekend": "주말"}

Level = Tuple[int, int]


def ladder(lanes: int, threads: int) -> List[Level]:
    """세기 사다리 - 갈래를 반씩 (1 까지), 그다음 스레드를 반씩 (1 까지). 7x8 -> 4x8 -> 2x8 -> 1x8 -> 1x4 -> 1x2 -> 1x1.

    갈래(프로세스)부터 줄인다 - 갈래가 CPU 와 NFS 요청을 함께 내고 (부하 시험: 갈래당 1~2코어), 스레드는
    요청만 낸다."""

    lanes, threads = max(1, int(lanes)), max(1, int(threads))
    steps = [(lanes, threads)]
    while lanes > 1:
        lanes = (lanes + 1) // 2
        steps.append((lanes, threads))
    while threads > 1:
        threads = (threads + 1) // 2
        steps.append((1, threads))
    return steps


def label(level: Optional[Level]) -> str:
    if not level:
        return "-"
    return f"{level[0]}x{level[1]}"


def parse_label(text: str) -> Optional[Level]:
    try:
        lanes, threads = str(text).lower().split("x", 1)
        return int(lanes), int(threads)
    except (ValueError, AttributeError):
        return None


def weight(text: str) -> int:
    """세기 이름을 견줄 수 - 갈래 x 스레드 (모르면 아주 큼)."""

    level = parse_label(text)
    return level[0] * level[1] if level else 1 << 30


# ---------------------------------------------------------------------------
# 쉴 때 · 걸린 것
# ---------------------------------------------------------------------------

@dataclass
class Reference:
    """견줄 '쉴 때' - 모르는 값은 None. `where`: start (걸기 전) · hold (멈춘 1분) · test (마지막 부하 시험)."""

    rtt: Optional[float] = None
    queue: Optional[float] = None
    blocked: Optional[float] = None
    where: str = ""

    def merged(self, newer: "Reference") -> "Reference":
        """새로 잰 것 - 못 잰 값은 앞의 것을 그대로."""

        return Reference(
            rtt=newer.rtt if newer.rtt is not None else self.rtt,
            queue=newer.queue if newer.queue is not None else self.queue,
            blocked=newer.blocked if newer.blocked is not None else self.blocked,
            where=newer.where or self.where,
        )


def _ops(samples: Sequence[dict], key: str) -> int:
    return int(sum(float(sample.get(key) or 0) for sample in samples))


def summarize(samples: Sequence[dict], min_ops: int = QUIET_MIN_OPS) -> dict:
    """여러 벌을 한 벌로 - 왕복 · 줄은 op 무게 평균 (op 가 `min_ops` 보다 적으면 None), 나머지는 평균 · 메모리는 최고."""

    samples = [sample for sample in samples if sample]
    if not samples:
        return {}
    rtt = loadtest._rtt_per_op(samples) if _ops(samples, "rtt_ops") >= min_ops else None
    queue = loadtest._queue_per_op(samples) if _ops(samples, "queue_ops") >= min_ops else None

    def average(key: str) -> Optional[float]:
        values = [float(sample[key]) for sample in samples if sample.get(key) is not None]
        return sum(values) / len(values) if values else None

    memory = [float(sample["memory"]) for sample in samples if sample.get("memory") is not None]
    return {
        "rtt": rtt, "rtt_ops": _ops(samples, "rtt_ops"),
        "queue": queue, "queue_ops": _ops(samples, "queue_ops"),
        "blocked_others": average("blocked_others"), "others": average("others"),
        "ours": average("ours"), "memory": max(memory) if memory else None,
        "cpu_count": max((int(sample.get("cpu_count") or 0) for sample in samples), default=0),
    }


def reference_from(samples: Sequence[dict], where: str) -> Reference:
    body = summarize(samples)
    return Reference(rtt=body.get("rtt"), queue=body.get("queue"), blocked=body.get("blocked_others"),
                     where=where)


def fallback_reference(data_dir: Path) -> Optional[Reference]:
    """마지막 부하 시험의 바탕 - 걸기 전에 왕복을 못 쟀을 때 (계정 마운트에 op 가 거의 없던 밤)."""

    try:
        result = loadtest.load_last(Path(data_dir))
    except Exception:  # 시험 결과를 못 읽어도 안전장치는 돈다 (문턱만으로)
        logger.debug("부하 시험 결과를 읽지 못했습니다", exc_info=True)
        return None
    base = getattr(result, "baseline", None)
    if base is None or base.rtt is None:
        return None
    return Reference(rtt=base.rtt, queue=base.queue, blocked=base.blocked, where="test")


def _limits(settings) -> Tuple[float, float, float]:
    return (float(getattr(settings, "daytime_max_others_cpu_pct", 60) or 60),
            float(getattr(settings, "daytime_max_blocked_others", 4) or 4),
            float(getattr(settings, "daytime_max_nfs_rtt_ms", 20) or 20))


def check(sample: dict, ref: Reference, settings, daytime: bool, min_ops: int = MIN_OPS
          ) -> Tuple[str, List[str]]:
    """한 벌을 쉴 때와 견준다 - `(글자, 까닭)`. 글자는 `LETTERS` 차례."""

    if not sample:
        return "", []
    cpu_limit, blocked_limit, rtt_limit = _limits(settings)
    letters: List[str] = []
    reasons: List[str] = []
    rtt = sample.get("rtt") if (sample.get("rtt_ops") or 0) >= min_ops else None
    if rtt is not None:
        base = ref.rtt
        risen = base is not None and rtt >= max(base * loadtest.RTT_RISE, base + loadtest.RTT_RISE_MIN_MS)
        if risen or rtt >= rtt_limit / 2:
            letters.append("r")
            reasons.append(f"NFS 왕복 {rtt:.1f}ms" + (f" (쉴 때 {base:.1f}ms)" if base is not None
                                                      else f" (문턱의 절반 {rtt_limit / 2:.0f}ms)"))
    queue = sample.get("queue") if (sample.get("queue_ops") or 0) >= min_ops else None
    if queue is not None:
        base_queue = ref.queue or 0.0
        if queue >= max(base_queue * loadtest.QUEUE_RISE, base_queue + loadtest.QUEUE_RISE_MIN_MS):
            letters.append("q")
            reasons.append(f"NFS 줄 {queue:.1f}ms (쉴 때 {base_queue:.1f}ms)")
    blocked = sample.get("blocked_others")
    if blocked is not None:
        base_blocked = ref.blocked or 0.0
        if blocked >= base_blocked + loadtest.BLOCKED_RISE or blocked >= blocked_limit:
            letters.append("d")
            reasons.append(f"남 D 대기 {blocked:.1f} (쉴 때 {base_blocked:.1f})")
    memory = sample.get("memory")
    if memory is not None and memory >= loadtest.MEMORY_PERCENT:
        letters.append("m")
        reasons.append(f"메모리 {memory:.0f}%")
    others = sample.get("others")
    if daytime and others is not None and others >= cpu_limit:
        letters.append("o")
        reasons.append(f"남 CPU {others:.0f}% (문턱 {cpu_limit:.0f}%)")
    return "".join(letters), reasons


def heavy_without_us(quiet: dict, settings, daytime: bool) -> List[str]:
    """우리가 선 동안에도 설정 문턱을 넘나 - 넘으면 남의 부하다 (까닭들). 메모리는 빼고 본다 - 선 동안에도
    우리 프로세스가 쥔 메모리는 그대로라 우리 탓인지 가를 수 없다."""

    if not quiet:
        return []
    cpu_limit, blocked_limit, rtt_limit = _limits(settings)
    reasons = []
    rtt = quiet.get("rtt")
    if rtt is not None and rtt >= rtt_limit:
        reasons.append(f"NFS 왕복 {rtt:.1f}ms (문턱 {rtt_limit:.0f}ms)")
    blocked = quiet.get("blocked_others")
    if blocked is not None and blocked >= blocked_limit:
        reasons.append(f"남 D 대기 {blocked:.1f} (문턱 {blocked_limit:.0f})")
    others = quiet.get("others")
    if daytime and others is not None and others >= cpu_limit:
        reasons.append(f"남 CPU {others:.0f}% (문턱 {cpu_limit:.0f}%)")
    return reasons


# ---------------------------------------------------------------------------
# 안전장치
# ---------------------------------------------------------------------------

def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LoadGuard:
    """세기 사다리 위의 지금 자리와 상태 (걸기 · 멈춤 · 남의 부하로 쉼). `observe` 가 벌마다 정한다.

    바뀔 때마다 `on_level(갈래, 스레드)` - 갈래 0 이면 모두 선다. 부르는 쪽이 묶음들이 보는 공유 값을 고친다
    (`nightly_scan._Throttle.set_level`)."""

    def __init__(self, lanes: int, threads: int, settings, mode: str = "night", daytime: bool = False,
                 day_hours: Optional[Callable[[], bool]] = None,
                 on_level: Optional[Callable[[int, int], None]] = None,
                 journal: Optional["Journal"] = None, clock: Callable[[], float] = time.monotonic):
        self.steps = ladder(lanes, threads)
        self.index = 0
        self.state = STATE_RUN
        self.ref = Reference()
        self.mode = mode
        self.daytime = bool(daytime)
        self._day_hours = day_hours
        self._settings = settings
        self._on_level = on_level
        self._journal = journal
        self._clock = clock
        self._lock = threading.Lock()
        self._flagged: List[dict] = []      # 잇달아 걸린 벌들
        self._flag_letters = ""
        self._brake: List[dict] = []        # 멈춘 까닭이 된 벌들
        self._brake_letters = ""
        self._quiet: List[dict] = []        # 선 뒤의 벌들
        self._calm = 0
        self._held_at: Optional[float] = None
        self._since = _utc_iso()
        self._reason = ""
        self._capped: set = set()
        self.trips: Dict[int, int] = {}
        # 실행 끝 요약 (`RunSummary`)
        self.holds = 0
        self.steps_down = 0
        self.lowest = 0                     # 가장 낮았던 사다리 자리
        self.held_seconds = 0.0
        self.events: List[dict] = []

    # -- 읽기 --
    @property
    def level(self) -> Level:
        return self.steps[self.index]

    @property
    def top(self) -> Level:
        return self.steps[0]

    def lowest_label(self) -> str:
        return label(self.steps[self.lowest])

    def note(self) -> str:
        """1분 줄 끝에 - 멈췄거나 낮춘 동안만."""

        with self._lock:
            if self.state == STATE_HOLD:
                return f"안전장치 멈춤 ({label(self.level)}에서, 지켜보는 중)"
            if self.state == STATE_WAIT:
                return "안전장치 쉼 (남의 부하가 잦아들기를 기다림)"
            if self.index:
                return f"안전장치 {label(self.level)}/{label(self.top)}"
            return ""

    def board(self) -> dict:
        """진행 보기에 실을 것 (`scan_now.BOARD`)."""

        with self._lock:
            return {"state": self.state, "level": label(self.level), "top": label(self.top),
                    "since": self._since, "reason": self._reason, "holds": self.holds,
                    "steps_down": self.steps_down, "lowest": label(self.steps[self.lowest]),
                    "mode": self.mode}

    # -- 바탕 --
    def set_reference(self, samples: Sequence[dict], where: str = "start",
                      fallback: Optional[Reference] = None) -> None:
        measured = reference_from(samples, where)
        with self._lock:
            ref = self.ref.merged(measured)
            if ref.rtt is None and fallback is not None:
                ref = Reference(rtt=fallback.rtt,
                                queue=ref.queue if ref.queue is not None else fallback.queue,
                                blocked=ref.blocked if ref.blocked is not None else fallback.blocked,
                                where=fallback.where)
            self.ref = ref

    def close(self) -> None:
        """실행이 끝났다 - 선 채로 끝났으면 그 시간도 센다."""

        with self._lock:
            if self._held_at is not None:
                self.held_seconds += self._clock() - self._held_at
                self._held_at = None

    def _day_now(self) -> bool:
        """낮 기준(남 CPU 문턱까지)으로 보나 - 낮 실행이거나, 밤 · 주말 실행이 사람이 일하는 시각에 있을 때
        (`day_hours`, `nightly_scan.working_hours`). 2026-12-20 사용자 "주말 출근한 인원들의 실제 작업 부하가
        느껴지면 다시 세기를 낮추는 (주말 낮) 보험". NFS 왕복 · 남 D 대기 · 메모리는 늘 본다."""

        if self.daytime:
            return True
        if self._day_hours is None:
            return False
        try:
            return bool(self._day_hours())
        except Exception:  # pragma: no cover - 시계를 못 읽으면 밤 기준
            return False

    # -- 벌마다 --
    def observe(self, sample: Optional[dict]) -> None:
        if not sample:
            return
        actions: List[Tuple[str, dict]] = []
        with self._lock:
            if self.state == STATE_RUN:
                actions = self._while_running(sample)
            else:
                actions = self._while_held(sample)
        for kind, fields in actions:
            self._tell(kind, fields)

    def _while_running(self, sample: dict) -> List[Tuple[str, dict]]:
        letters, reasons = check(sample, self.ref, self._settings, self._day_now())
        if not letters:
            self._flagged = []
            self._flag_letters = ""
            self._calm += 1
            if self._calm >= UP_SAMPLES and self.index > 0:
                self._calm = 0
                return self._step_up()
            return []
        self._calm = 0
        self._flagged.append(sample)
        self._flag_letters += letters
        if "m" not in letters and len(self._flagged) < BRAKE_SAMPLES:
            return []
        # 멈춘다 - 서는 것은 `on_level` 이 공유 값을 고치는 순간 (순회는 1초 안에 듣는다)
        self._brake = list(self._flagged)
        letters = "".join(letter for letter, _name in LETTERS if letter in self._flag_letters)
        self._brake_letters = letters
        self._flagged = []
        self._flag_letters = ""
        self._quiet = []
        self.state = STATE_HOLD
        self.holds += 1
        self._held_at = self._clock()
        self._since = _utc_iso()
        self._reason = ", ".join(reasons)
        brake = summarize(self._brake, min_ops=MIN_OPS)
        return [(KIND_HOLD, {"letters": letters, "reasons": reasons, "level": label(self.level),
                             "values": _values(brake, self.ref)})]

    def _while_held(self, sample: dict) -> List[Tuple[str, dict]]:
        if self.state == STATE_WAIT and heavy_without_us(summarize([sample]), self._settings, self._day_now()):
            # 남의 부하가 아직 - 우리 없는 1분을 처음부터 다시 센다 (반쯤 잦아든 1분과 견주면 우리 탓을 놓친다)
            del self._quiet[SETTLE_SAMPLES:]
            return []
        self._quiet.append(sample)
        if len(self._quiet) > SETTLE_SAMPLES + MONITOR_SAMPLES:
            # 오래 쉬는 동안 (남의 부하) 쌓이지 않게 - 서는 중 벌과 마지막 1분만
            del self._quiet[SETTLE_SAMPLES:-MONITOR_SAMPLES]
        usable = self._quiet[SETTLE_SAMPLES:]
        if len(usable) < MONITOR_SAMPLES:
            return []
        window = usable[-MONITOR_SAMPLES:]
        quiet = summarize(window)
        heavy = heavy_without_us(quiet, self._settings, self._day_now())
        if heavy:
            if self.state != STATE_WAIT:
                self.state = STATE_WAIT
                self._reason = ", ".join(heavy)
                self._since = _utc_iso()
                return [(KIND_WAIT, {"reasons": heavy, "level": label(self.level),
                                     "values": _values(quiet, self.ref)})]
            return []
        # 우리 없이 가볍다 - 걸 때가 쉴 때보다 올랐나 (우리 탓) 를 쉴 때를 새 바탕으로 다시 견준다
        before = self.index
        quiet_ref = reference_from(window, "hold")
        brake = summarize(self._brake, min_ops=MIN_OPS)
        letters, reasons = check(brake, self.ref.merged(quiet_ref), self._settings, daytime=False)
        ours = "".join(letter for letter in letters if letter in "rqd")
        # 쉴 때 왕복을 못 쟀다 (우리 없이는 op 가 거의 없다) - 걸 때 왕복이 걸렸으면 그 부하는 우리 것이다
        if not ours and quiet_ref.rtt is None and "r" in self._brake_letters:
            ours = "r"
        if "m" in self._brake_letters:
            # 메모리는 우리 프로세스가 쥔 채라 쉴 때로 가를 수 없다 - 한 갈래까지 바로, 이미 그 아래면 한 단계 더
            memory = next(index for index, step in enumerate(self.steps) if step[0] == 1)
            self.index = memory if self.index < memory else min(self.index + 1, len(self.steps) - 1)
        elif ours:
            self.index = min(self.index + 1, len(self.steps) - 1)
        held = self._clock() - (self._held_at or self._clock())
        self.held_seconds += held
        self._held_at = None
        self.ref = self.ref.merged(quiet_ref)
        self.state = STATE_RUN
        self._since = _utc_iso()
        self._calm = 0
        self._quiet = []
        values = _values(brake, self.ref)
        if self.index != before:
            self.trips[before] = self.trips.get(before, 0) + 1
            self.steps_down += 1
            self.lowest = max(self.lowest, self.index)
            self._reason = ", ".join(reasons) or ("메모리" if "m" in self._brake_letters else "")
            return [(KIND_DOWN, {"from": label(self.steps[before]), "to": label(self.level),
                                 "letters": ours or self._brake_letters, "reasons": reasons,
                                 "held": round(held, 1), "values": values})]
        self._reason = ""
        return [(KIND_SAME, {"level": label(self.level), "held": round(held, 1), "values": values,
                             "bottom": self.index == len(self.steps) - 1 and bool(ours)})]

    def _step_up(self) -> List[Tuple[str, dict]]:
        target = self.index - 1
        if self.trips.get(target, 0) >= CAP_TRIPS:
            if target in self._capped:
                return []
            self._capped.add(target)
            return [(KIND_CAP, {"level": label(self.level), "to": label(self.steps[target]),
                                "trips": self.trips[target]})]
        before = self.index
        self.index = target
        self._since = _utc_iso()
        return [(KIND_UP, {"from": label(self.steps[before]), "to": label(self.level)})]

    # -- 알리기 --
    def _apply(self) -> None:
        if self._on_level is None:
            return
        with self._lock:
            lanes, threads = self.level
            if self.state != STATE_RUN:
                lanes = 0
        try:
            self._on_level(lanes, threads)
        except Exception:  # pragma: no cover - 공유 값을 못 고쳐도 재기는 계속
            logger.exception("부하 안전장치가 세기를 고치지 못했습니다")

    def _tell(self, kind: str, fields: dict) -> None:
        mode = MODE_NAMES.get(self.mode, self.mode)
        if kind == KIND_HOLD:
            self._apply()
            logger.warning("%s%s %s 에서 %s. 우리 없이 1분 지켜본 뒤 다시 겁니다", HOLD_PREFIX, mode,
                           fields["level"], ", ".join(fields["reasons"]))
        elif kind == KIND_DOWN:
            self._apply()
            logger.warning("%s%s %s -> %s (%s). 15분 여유면 한 단계씩 되돌립니다", DOWN_PREFIX, mode,
                           fields["from"], fields["to"],
                           ", ".join(fields["reasons"]) or LETTER_NAMES.get(fields["letters"][:1], ""))
        elif kind == KIND_SAME:
            self._apply()
            logger.info("부하 안전장치 다시 - %s %s 그대로 (%.0f초 쉼, %s)", mode, fields["level"],
                        fields["held"], "가장 낮은 세기" if fields.get("bottom")
                        else "쉴 때도 비슷해 남의 부하가 잠깐 오른 것")
        elif kind == KIND_WAIT:
            logger.info("부하 안전장치 - 우리 없이도 무거워 잦아들 때까지 쉽니다 (%s)", ", ".join(fields["reasons"]))
        elif kind == KIND_UP:
            self._apply()
            logger.info("%s%s %s -> %s (15분 여유)", UP_PREFIX, mode, fields["from"], fields["to"])
        elif kind == KIND_CAP:
            logger.info("부하 안전장치 - %s 은(는) 이 실행에서 %d번 낮춘 세기라 되돌리지 않습니다 (%s 그대로)",
                        fields["to"], fields["trips"], fields["level"])
        event = {"kind": kind, "mode": self.mode, "top": label(self.top), **fields}
        self.events.append(event)
        if self._journal is not None:
            self._journal.write(event)


def _values(sample: dict, ref: Reference) -> dict:
    """기록 파일에 남길 숫자 (반올림)."""

    def rounded(value, digits=2):
        return None if value is None else round(float(value), digits)

    return {"rtt": rounded(sample.get("rtt")), "ref_rtt": rounded(ref.rtt),
            "queue": rounded(sample.get("queue")), "ref_queue": rounded(ref.queue),
            "blocked": rounded(sample.get("blocked_others"), 1), "ref_blocked": rounded(ref.blocked, 1),
            "memory": rounded(sample.get("memory"), 0), "others": rounded(sample.get("others"), 0),
            "ours": rounded(sample.get("ours"), 0), "ops": int(sample.get("rtt_ops") or 0),
            "ref_where": ref.where}


class GuardLoop:
    """`GUARD_SECONDS` 마다 한 벌을 재 안전장치에 먹인다 (스캔을 맡은 프로세스의 스레드 하나)."""

    def __init__(self, guard: LoadGuard, meter, interval: Optional[float] = None,
                 on_sample: Optional[Callable[[LoadGuard], None]] = None):
        self.guard = guard
        self._meter = meter
        self._interval = float(GUARD_SECONDS if interval is None else interval)
        self._on_sample = on_sample
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def baseline(self, seconds: float = BASE_SECONDS, fallback: Optional[Reference] = None) -> None:
        """걸기 전의 '쉴 때'. 재지 못하는 장비(/proc 없음)거나 계정이 NFS 위에 없으면 (잴 왕복이 없다) 기다리지
        않는다."""

        sample = None
        try:
            if not self._meter.available():
                self.guard.set_reference([], "start", fallback=fallback)
                return
            self._meter.prime()
            if seconds > 0 and getattr(self._meter, "watches_nfs", lambda: True)():
                self._stop.wait(seconds)
            sample = self._meter.sample()
        except Exception:  # 재는 쪽 때문에 스캔이 멈추면 안 된다
            logger.debug("안전장치 바탕을 재지 못했습니다", exc_info=True)
        self.guard.set_reference([sample] if sample else [], "start", fallback=fallback)

    def tick(self) -> None:
        try:
            sample = self._meter.sample()
        except Exception:
            logger.debug("안전장치 한 벌을 재지 못했습니다", exc_info=True)
            return
        try:
            self.guard.observe(sample)
            if self._on_sample is not None:
                self._on_sample(self.guard)
        except Exception:  # pragma: no cover - 방어적 처리
            logger.exception("부하 안전장치 판정 실패")

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            self.tick()

    def start(self) -> None:
        thread = threading.Thread(target=self._loop, name="smvwp-guard", daemon=True)
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=self._interval + 5)


# ---------------------------------------------------------------------------
# 기록 파일 - 장비마다 `logs/loadguard-<장비>.jsonl`
# ---------------------------------------------------------------------------

JOURNAL_MAX_BYTES = 1_000_000
JOURNAL_GLOB = "loadguard-*.jsonl"


def _host() -> str:
    return socket.gethostname().split(".")[0] or "host"


def journal_path(data_dir: Path, host: Optional[str] = None) -> Path:
    """NFS 위라 장비마다 따로 (여럿이 한 파일 끝에 덧붙이는 것은 안전하지 않다)."""

    return Path(data_dir) / "logs" / f"loadguard-{host or _host()}.jsonl"


class Journal:
    """안전장치가 한 일을 한 줄씩 - 창 · 진단이 읽는다 (`read_events`). 못 써도 스캔은 계속."""

    def __init__(self, data_dir: Path, run_id: str = "", host: Optional[str] = None):
        self.path = journal_path(data_dir, host)
        self._run_id = run_id
        self._host = host or _host()
        self._lock = threading.Lock()

    def write(self, event: dict) -> None:
        record = {"at": _utc_iso(), "host": self._host, "run_id": self._run_id, **event}
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if self.path.stat().st_size > JOURNAL_MAX_BYTES:
                        os.replace(str(self.path), str(self.path) + ".1")
                except OSError:
                    pass
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                logger.debug("안전장치 기록을 쓰지 못했습니다: %s", self.path, exc_info=True)


def _at(event: dict) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(str(event.get("at") or ""))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def read_events(data_dir: Path, days: float = 7.0, now: Optional[datetime] = None) -> List[dict]:
    """모든 장비의 기록에서 최근 `days` 일 - 오래된 것부터."""

    logs = Path(data_dir) / "logs"
    since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    events = []
    try:
        # 넘긴 파일(옛것)부터 - 같은 초의 줄은 읽은 차례 그대로 둔다 (아래 정렬은 흔들리지 않는다)
        names = sorted(logs.glob(JOURNAL_GLOB + ".1")) + sorted(logs.glob(JOURNAL_GLOB))
    except OSError:
        return []
    for path in names:
        try:
            with open(path, encoding="utf-8") as handle:
                lines = handle.readlines()
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            when = _at(event)
            if when is not None and when >= since:
                event["_at"] = when
                events.append(event)
    events.sort(key=lambda event: event["_at"])
    return events


@dataclass
class Tally:
    """한 때(낮 · 밤 · 주말)의 기록 묶음."""

    holds: int = 0
    downs: int = 0
    waits: int = 0
    lowest: str = ""        # 가장 낮게 내린 세기 (낮춘 적 없으면 "")
    top: str = ""
    last: Optional[datetime] = None


def tally(events: Sequence[dict]) -> Dict[str, Tally]:
    out: Dict[str, Tally] = {}
    for event in events:
        item = out.setdefault(str(event.get("mode") or "night"), Tally())
        kind = event.get("kind")
        if kind == KIND_HOLD:
            item.holds += 1
        elif kind == KIND_DOWN:
            item.downs += 1
            to = str(event.get("to") or "")
            if to and (not item.lowest or weight(to) < weight(item.lowest)):
                item.lowest = to
        elif kind == KIND_WAIT:
            item.waits += 1
        item.top = str(event.get("top") or item.top)
        item.last = event.get("_at") or item.last
    return out


def code_token(events: Sequence[dict]) -> str:
    """오류 보고 한 줄 끝 - `G<멈춤>-<낮춤>-<가장 낮게>` (낮춘 적 없으면 `x`). 기록이 없으면 ""."""

    holds = sum(1 for event in events if event.get("kind") == KIND_HOLD)
    downs = [event for event in events if event.get("kind") == KIND_DOWN]
    if not holds and not downs:
        return ""
    lowest = min((str(event.get("to") or "") for event in downs), key=weight, default="")
    return f"G{holds}-{len(downs)}-{lowest or 'x'}"


def event_text(event: dict) -> str:
    """한 줄 - `12-16 10:42 낮 멈춤 7x8 - NFS 왕복 3.2ms (쉴 때 0.6ms) [장비]`."""

    when = event.get("_at") or _at(event)
    stamp = when.astimezone().strftime("%m-%d %H:%M:%S") if when is not None else "?"
    mode = MODE_NAMES.get(str(event.get("mode") or ""), str(event.get("mode") or ""))
    kind = str(event.get("kind") or "")
    name = KIND_NAMES.get(kind, kind)
    if kind in (KIND_DOWN, KIND_UP):
        what = f"{event.get('from')} -> {event.get('to')}"
    elif kind == KIND_CAP:
        what = f"{event.get('to')} 안 올림 ({event.get('trips')}번 낮춘 세기)"
    else:
        what = str(event.get("level") or "")
    reasons = ", ".join(event.get("reasons") or [])
    values = event.get("values") or {}
    numbers = []
    for key, name_ in (("rtt", "왕복"), ("queue", "줄"), ("blocked", "남대기"), ("others", "남CPU"),
                       ("ours", "우리CPU"), ("memory", "메모리")):
        value = values.get(key)
        if value is None:
            continue
        ref = values.get("ref_" + key)
        numbers.append(f"{name_} {value}" + (f"/{ref}" if ref is not None else ""))
    if values.get("ops"):
        numbers.append(f"op {values['ops']}")
    if event.get("held"):
        numbers.append(f"{event['held']:.0f}초 쉼")
    tail = " [" + " ".join(part for part in (str(event.get("host") or "?"), str(event.get("run_id") or "")) if part) + "]"
    body = f"{stamp} {mode} {name} {what}"
    if reasons:
        body += f" - {reasons}"
    if numbers:
        body += f" ({' · '.join(numbers)})"
    return body + tail
