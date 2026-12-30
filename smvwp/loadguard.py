"""부하 안전장치 - 스캔이 도는 동안 10초마다 재고, 남이 느끼는 부하를 올렸으면 바로 멈춘다 (2026-12-16).

사용자 "현재의 부하판단에 잘못 걸었다 싶으면 즉시 안전장치 발동해서 중지하거나, 중지해 놓고 모니터링 후
더 낮은 부하를 걸고 보고 체계까지 이어질 수 있나". 예전 장치(`loadwatch` 의 `DayGate` · `NightGovernor`)는
1분 표본이었고, 폴더 사이에서만 들어 폴더 하나(낮 5분 · 밤 15분)를 다 걷고서야 섰다.

## 낮과 밤의 기준이 다르다 (2026-12-24)

사용자 "마지막 완료일이 전부 다 오래되었음 · 멈춤에서 대응을 못 하는 건가 · 평일 밤 7x16 인데 너무 안 돌아".
판 .16.1 ~ .23.3 은 밤 · 주말도 낮과 같은 기준(쉴 때의 2배 · +1ms)으로 봤다. 그런데 7x16 은 **걸기만 해도**
왕복이 0.3 ~ 0.8ms 에서 5 ~ 10ms 로 오른다 (부하 시험 T1210.5 · T1211.2 · T1213.8 - 남의 부하가 없는 날의
정상값이다). 그 부하 시험 숫자로 밤을 흉내 내면 (`tests/test_night_strength.py`) 몇 분 만에 1x16 ~ 1x8 까지
내려가고, 두 번 낮춘 세기로는 다시 오르지 않아 그 실행 내내 설정한 세기의 20% 안팎으로 돈다.

- **평일 낮 실행** (`strict`): 그대로. 사람이 일하는 때라 '남이 느끼는 것이 오르면' 걸린다 (2026-12-13 결정).
- **밤 · 주말 · 공휴일**: 사람이 없으니 설정한 세기 그대로 건다. 남이 정말 불편할 만큼 우리가 올렸을 때만 -
  r · q 는 문턱(`NIGHT_RTT_MS` 와 설정 가운데 큰 쪽)을 넘고 쉴 때의 `LIMIT_RISE` 배를 넘을 때, d 는 쉴 때보다
  문턱(4)만큼 넘게 `NIGHT_BLOCKED_SAMPLES`(3분) 이어질 때.
- 밤 · 주말 실행이 사람이 일하는 시각(주말 · 공휴일 낮)에 있으면 o (남 CPU) 도 본다 (2026-12-20 '주말 낮 보험').
  걸리면 서서 기다리지 않고 남이 바쁜 동안만 약하게(`ASIDE_THREADS`) 이어 간다.

## 흐름

1. 걸기 - `GUARD_SECONDS` 마다 한 벌 (`loadtest.Meter` - 부하 시험과 같은 것: 계정 마운트의 메타데이터
   op 왕복 · 이 장비 안 NFS 줄 · 남 D 대기 · 메모리 · 남 CPU). 글자는 r 왕복, q 줄, d 남 D 대기, m 메모리
   90% 넘음, o 남 CPU 가 설정 문턱을 넘음 (사람이 일하는 시각만). 기준은 위와 `check`.
2. `BRAKE_SAMPLES` 벌 잇달아 걸리면 **바로 멈춘다** - 모든 묶음의 순회 스레드가 1초 안에 읽던 자리에서
   선다 (`walker` 의 `hold`, `loadwatch.VolumeGate.permit`). 읽던 폴더는 버리지 않는다. 메모리는 한 벌로.
3. 지켜보기 - 우리 없이 1분 (`MONITOR_SAMPLES`, 첫 벌은 멈추는 중이라 버림).
   - 우리 없이 가볍고 걸 때가 쉴 때보다 올랐으면 우리 탓 - **한 단계 낮춰** 다시 건다
     (7x8 -> 4x8 -> 2x8 -> 1x8 -> 1x4 -> 1x2 -> 1x1, `ladder`). 메모리면 바로 한 갈래로.
   - 걸 때와 쉴 때가 같으면 남의 부하 - 같은 세기로 다시 건다.
   - 낮 실행에서 우리 없이도 무거우면 (설정 문턱을 넘음) 잦아들기를 기다리되 `WAIT_SECONDS` 까지만 - 넘으면
     약하게 이어 간다 (`aside`). 남이 온종일 바쁜 날 한 폴더도 못 재던 것을 막는다. 남의 부하가
     `EASE_SAMPLES`(3분) 잦아들면 멈추기 전 세기로 바로 돌아온다.
   이 1분이 새 '쉴 때' 다. 가장 낮은 세기에서도 걸리면 그것도 '쉴 때' 로 삼는다 (서고 걷기를 되풀이하지 않게).
4. 되돌리기 - `UP_SAMPLES` (15분) 치 여유가 쌓이면 한 단계 되돌린다 (2026-12-07 사용자 결정 '한 단계씩
   낮추고 되돌림'). 사이에 한 벌 튀면 처음부터가 아니라 `CALM_COST` 벌만 깎는다. 같은 세기에서 한 시간
   (`CAP_SECONDS`) 안에 `CAP_TRIPS` 번 낮췄으면 그 한 시간은 그 세기로 올리지 않는다 - 예전에는 실행이 끝날
   때까지라, 80시간짜리 연휴 실행이 첫날 밤의 두 번으로 끝까지 묶였다.
5. 알리기 - 경고 한 줄 (터미널 `[SM W-…]`), 기록 파일 `logs/loadguard-<장비>.jsonl` (`Journal`), 진행 보기의
   알약 (`board`), 실행 끝 요약 줄, 오류 보고의 한 줄 끝 `G…` 와 '자세히 복사', 세기 창, 진단 코드 Q, 현황
   '하루 한 바퀴 되나' 의 세기마다 돈 시간 (`usage`).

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

from . import answers, loadtest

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
# 이만큼 (15분) 치 여유가 쌓이면 한 단계 되돌린다. 걸린 벌 하나는 `CALM_COST` 벌만큼 깎는다.
UP_SAMPLES = 90
CALM_COST = 6
# 같은 세기에서 `CAP_SECONDS` 안에 이만큼 낮췄으면 그동안은 그 세기로 다시 올리지 않는다 (오르내림 막기).
CAP_TRIPS = 2
CAP_SECONDS = 3600.0
# 밤 · 주말의 왕복 · 줄 문턱 (ms) - 설정(낮 문턱)을 이보다 낮게 적었어도 밤에는 여기까지 건다.
NIGHT_RTT_MS = 20.0
# 밤 · 주말의 남 D 대기 - 쉴 때보다 이만큼 (설정이 더 크면 그것) 넘게, `NIGHT_BLOCKED_SAMPLES` 벌(3분) 이어질 때만.
# 남의 배치가 제 디스크를 기다리는 것은 우리 탓이 아니고 금방 지나간다.
NIGHT_BLOCKED = 4.0
NIGHT_BLOCKED_SAMPLES = 18
# 문턱을 넘은 값이 쉴 때의 이 배는 돼야 우리가 올린 것으로 본다 (쉴 때도 무겁던 것은 남의 부하).
LIMIT_RISE = 1.5
# 쉴 때 메모리가 이미 90% 를 넘었으면 우리가 이만큼 (%p) 더 올렸을 때만 걸린다.
MEMORY_RISE = 2.0
# 우리 없이도 무거울 때 (낮 실행) 이만큼만 서서 기다린다 - 넘으면 약하게 이어 간다.
WAIT_SECONDS = 600.0
# 선 채로 이만큼 한 벌도 못 쟀으면 (/proc 를 못 읽음 · 재는 쪽의 오류) 한 단계 낮춰 다시 건다. 예전에는 다시 걸 근거가
# 없어 아침까지 모두 서 있었다 (2026-12-26 점검). 도는 동안 못 재는 것은 그대로 둔다.
BLIND_SECONDS = 180.0
BLIND_REASON = "부하를 잴 수 없음"
# 한 벌을 재는 데 이보다 오래 걸리면 못 잰 것으로 친다.
SAMPLE_SECONDS = 30.0
# 남의 부하가 이만큼 (3분) 잦아들면 약하게 이어 가던 것을 멈추기 전 세기로.
EASE_SAMPLES = 18
# 남이 바쁜 동안 이어 갈 세기 - 한 갈래에 스레드 이만큼까지 (평일 낮은 더 약하게).
ASIDE_THREADS = 8
ASIDE_THREADS_DAY = 2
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
KIND_ASIDE = "aside"    # 남의 부하 - 잦아들 때까지 약하게 이어 간다 (2026-12-24)
KIND_UP = "up"          # 15분 여유 - 한 단계 되돌림 (남의 부하가 잦아들면 멈추기 전 세기로)
KIND_CAP = "cap"        # 한 시간에 두 번 낮춘 세기라 되돌리지 않는다
KIND_NAMES = {KIND_HOLD: "멈춤", KIND_DOWN: "낮춤", KIND_SAME: "같은 세기로 다시", KIND_WAIT: "남의 부하로 쉼",
              KIND_ASIDE: "남의 부하 - 약하게 이어감", KIND_UP: "되돌림", KIND_CAP: "되돌리지 않음"}

# 로그 머리말 - 진단(`field_check`)이 옛 로그에서도 센다.
HOLD_PREFIX = "부하 안전장치 멈춤 - "
DOWN_PREFIX = "부하 안전장치 낮춤 - "
UP_PREFIX = "부하 안전장치 되돌림 - "
ASIDE_PREFIX = "부하 안전장치 약하게 - "

LETTERS = (
    ("r", "NFS 왕복이 느려짐 (낮: 쉴 때의 2배 · +1ms, 밤 · 주말: 문턱 20ms 를 넘고 쉴 때의 1.5배)"),
    ("q", "이 장비 안 NFS 줄이 길어짐 (낮: 쉴 때의 2배 · +1ms, 밤 · 주말: 문턱 20ms)"),
    ("d", "남의 프로세스가 D 상태로 더 기다림 (밤 · 주말: 4개 넘게 3분)"),
    ("m", "메모리 90% 넘음"),
    ("o", "남 CPU 가 문턱을 넘음 (사람이 일하는 시각만)"),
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
    memory: Optional[float] = None

    def merged(self, newer: "Reference") -> "Reference":
        """새로 잰 것 - 못 잰 값은 앞의 것을 그대로."""

        return Reference(
            rtt=newer.rtt if newer.rtt is not None else self.rtt,
            queue=newer.queue if newer.queue is not None else self.queue,
            blocked=newer.blocked if newer.blocked is not None else self.blocked,
            where=newer.where or self.where,
            memory=newer.memory if newer.memory is not None else self.memory,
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
                     where=where, memory=body.get("memory"))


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


def night_limits(settings) -> Tuple[float, float]:
    """밤 · 주말의 `(왕복 · 줄 ms, 쉴 때보다 더 기다리는 남 D 수)` - 설정이 더 너그러우면 설정."""

    _cpu, blocked_limit, rtt_limit = _limits(settings)
    return max(NIGHT_RTT_MS, rtt_limit), max(NIGHT_BLOCKED, blocked_limit)


def check(sample: dict, ref: Reference, settings, daytime: bool, min_ops: int = MIN_OPS,
          strict: Optional[bool] = None, known: bool = False) -> Tuple[str, List[str]]:
    """한 벌을 쉴 때와 견준다 - `(글자, 까닭)`. 글자는 `LETTERS` 차례.

    `daytime` 은 사람이 일하는 시각인가 - 남 CPU 도 본다. `strict` (안 주면 `daytime`) 는 평일 낮 실행의 기준:
    남이 느끼는 것이 오르면 걸린다. 아니면 밤 · 주말의 기준: 문턱을 넘었고 쉴 때보다도 뚜렷이 오른 것만.
    `known` 이면 남의 부하인 줄 이미 알고 약하게 이어 가는 중 - 쉴 때와 견주기만 하고 절대 문턱은 안 본다."""

    if not sample:
        return "", []
    strict = bool(daytime) if strict is None else bool(strict)
    cpu_limit, _blocked_limit, rtt_limit = _limits(settings)
    night_rtt, night_blocked = night_limits(settings)
    letters: List[str] = []
    reasons: List[str] = []
    rtt = sample.get("rtt") if (sample.get("rtt_ops") or 0) >= min_ops else None
    if rtt is not None:
        base = ref.rtt
        clearly = base is None or rtt >= base * LIMIT_RISE
        if strict:
            flagged = (base is not None
                       and rtt >= max(base * loadtest.RTT_RISE, base + loadtest.RTT_RISE_MIN_MS))
            # 쉴 때를 모르거나 두 배까지는 아니어도 문턱의 절반을 넘게 올렸거나, 이미 문턱을 넘었거나
            flagged = flagged or (rtt >= rtt_limit / 2 and clearly) or (rtt >= rtt_limit and not known)
        else:
            flagged = rtt >= night_rtt and clearly
        if flagged:
            letters.append("r")
            limit = rtt_limit / 2 if strict else night_rtt
            reasons.append(f"NFS 왕복 {rtt:.1f}ms" + (f" (쉴 때 {base:.1f}ms)" if base is not None
                                                      else f" (문턱 {limit:.0f}ms)"))
    queue = sample.get("queue") if (sample.get("queue_ops") or 0) >= min_ops else None
    if queue is not None:
        base_queue = ref.queue or 0.0
        if strict:
            flagged = queue >= max(base_queue * loadtest.QUEUE_RISE, base_queue + loadtest.QUEUE_RISE_MIN_MS)
        else:
            flagged = queue >= max(night_rtt, base_queue * LIMIT_RISE)
        if flagged:
            letters.append("q")
            reasons.append(f"NFS 줄 {queue:.1f}ms (쉴 때 {base_queue:.1f}ms)")
    blocked = sample.get("blocked_others")
    if blocked is not None:
        base_blocked = ref.blocked or 0.0
        if blocked >= base_blocked + (loadtest.BLOCKED_RISE if strict else night_blocked):
            letters.append("d")
            reasons.append(f"남 D 대기 {blocked:.1f} (쉴 때 {base_blocked:.1f})")
    memory = sample.get("memory")
    if memory is not None and memory >= loadtest.MEMORY_PERCENT:
        # 쉴 때도 넘어 있었으면 (남의 것) 우리가 더 올렸을 때만
        full = ref.memory if ref.memory is not None and ref.memory >= loadtest.MEMORY_PERCENT else None
        if full is None or memory >= full + MEMORY_RISE:
            letters.append("m")
            reasons.append(f"메모리 {memory:.0f}%" + (f" (쉴 때 {full:.0f}%)" if full is not None else ""))
    others = sample.get("others")
    if daytime and not known and others is not None and others >= cpu_limit:
        letters.append("o")
        reasons.append(f"남 CPU {others:.0f}% (문턱 {cpu_limit:.0f}%)")
    return "".join(letters), reasons


def heavy_without_us(quiet: dict, settings, daytime: bool, strict: Optional[bool] = None,
                     ref: Optional[Reference] = None) -> List[str]:
    """우리가 선 동안에도 설정 문턱을 넘나 - 넘으면 남의 부하다 (까닭들). 메모리는 빼고 본다 - 선 동안에도
    우리 프로세스가 쥔 메모리는 그대로라 우리 탓인지 가를 수 없다.

    밤 · 주말(`strict` 아님)은 남 CPU 만, 그것도 사람이 일하는 시각에만 - 왕복 · 대기가 쉴 때도 높으면 그것을 새
    '쉴 때' 로 삼고 설정한 세기로 이어 간다. `ref` 는 멈추기 전의 쉴 때 - 남 D 대기는 그때보다 늘었어야 남이
    바빠진 것이다 (끊긴 마운트에 붙들려 늘 D 인 프로세스는 부하가 아니다)."""

    if not quiet:
        return []
    strict = bool(daytime) if strict is None else bool(strict)
    cpu_limit, blocked_limit, rtt_limit = _limits(settings)
    reasons = []
    rtt = quiet.get("rtt")
    if strict and rtt is not None and rtt >= rtt_limit:
        reasons.append(f"NFS 왕복 {rtt:.1f}ms (문턱 {rtt_limit:.0f}ms)")
    blocked = quiet.get("blocked_others")
    usual = (ref.blocked or 0.0) if ref is not None else 0.0
    if strict and blocked is not None and blocked >= max(blocked_limit, usual + loadtest.BLOCKED_RISE):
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
    (`nightly_scan._Throttle.set_level`). `daytime` 은 평일 낮 실행인가 - 기준이 다르다 (모듈 머리말)."""

    def __init__(self, lanes: int, threads: int, settings, mode: str = "night", daytime: bool = False,
                 day_hours: Optional[Callable[[], bool]] = None,
                 on_level: Optional[Callable[[int, int], None]] = None,
                 journal: Optional["Journal"] = None, clock: Callable[[], float] = time.monotonic):
        self.steps = ladder(lanes, threads)
        self.index = 0
        # 남의 부하가 잦아들 때까지 약하게 이어 갈 세기 (없으면 사다리의 `index` 자리)
        self.aside: Optional[Level] = None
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
        self._flagged: List[Tuple[dict, str]] = []   # 잇달아 걸린 벌들과 그 글자
        self._quick = 0                     # 그 가운데 바로 들을 것 (밤의 d 하나만은 뺀다) 이 이어진 벌 수
        self._brake: List[dict] = []        # 멈춘 까닭이 된 벌들
        self._brake_letters = ""
        self._quiet: List[dict] = []        # 선 뒤의 벌들 (남이 무거우면 비우고 다시)
        self._recent: List[dict] = []       # 선 뒤의 마지막 1분 - 무거웠든 아니든
        self._blame: Optional[Tuple[str, List[str]]] = None   # 남의 부하로 쉬기 시작할 때 - 우리 탓도 있었나
        self._before = Reference()          # 약하게 이어 가기 전의 쉴 때
        self._eased = 0
        self._calm = 0
        self._held_at: Optional[float] = None
        self._seen_at = clock()             # 마지막으로 한 벌을 잰 때
        self._since = _utc_iso()
        self._reason = ""
        self._capped: set = set()
        self.trips: Dict[int, List[float]] = {}   # 사다리 자리마다 낮춘 때들
        # 실행 끝 요약 (`RunSummary`)
        self.holds = 0
        self.steps_down = 0
        self._lowest: Level = self.steps[0]
        self.held_seconds = 0.0
        self.events: List[dict] = []

    # -- 읽기 --
    @property
    def level(self) -> Level:
        return self.aside if self.aside is not None else self.steps[self.index]

    @property
    def top(self) -> Level:
        return self.steps[0]

    def lowest_label(self) -> str:
        return label(self._lowest)

    def note(self) -> str:
        """1분 줄 끝에 - 멈췄거나 낮춘 동안만."""

        with self._lock:
            if self.state == STATE_HOLD:
                return f"안전장치 멈춤 ({label(self.level)}에서, 지켜보는 중)"
            if self.state == STATE_WAIT:
                return "안전장치 쉼 (남의 부하가 잦아들기를 기다림)"
            if self.aside is not None:
                return f"안전장치 {label(self.level)}/{label(self.top)} (남의 부하가 잦아들 때까지 약하게)"
            if self.index:
                return f"안전장치 {label(self.level)}/{label(self.top)}"
            return ""

    def board(self) -> dict:
        """진행 보기에 실을 것 (`scan_now.BOARD`)."""

        with self._lock:
            return {"state": self.state, "level": label(self.level), "top": label(self.top),
                    "since": self._since, "reason": self._reason, "holds": self.holds,
                    "steps_down": self.steps_down, "lowest": label(self._lowest),
                    "mode": self.mode, "aside": self.aside is not None}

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
                                where=fallback.where, memory=ref.memory)
            if not self.daytime and ref.rtt is not None:
                # 걸기 전 10초는 짧다 - 남의 느린 op 하나로 부푼 바탕에 눈이 멀지 않게 문턱까지만 믿는다
                # (멈춘 1분으로 잰 것은 그대로 믿는다 - 그때는 쉴 때도 무겁던 것이 맞다)
                ref.rtt = min(ref.rtt, night_limits(self._settings)[0])
            self.ref = ref

    def close(self) -> None:
        """실행이 끝났다 - 선 채로 끝났으면 그 시간도 센다."""

        with self._lock:
            if self._held_at is not None:
                self.held_seconds += self._clock() - self._held_at
                self._held_at = None

    def _day_now(self) -> bool:
        """남 CPU 문턱까지 보나 - 낮 실행이거나, 밤 · 주말 실행이 사람이 일하는 시각에 있을 때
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
        """한 벌 (못 쟀으면 None)."""

        actions: List[Tuple[str, dict]] = []
        with self._lock:
            if not sample:
                actions = self._while_blind()
            else:
                self._seen_at = self._clock()
                actions = self._while_running(sample) if self.state == STATE_RUN else self._while_held(sample)
        for kind, fields in actions:
            self._tell(kind, fields)

    def _while_blind(self) -> List[Tuple[str, dict]]:
        if self.state == STATE_RUN or self._clock() - self._seen_at < BLIND_SECONDS:
            return []
        before = self.level
        self._lower()
        held = round(self._resume(Reference()), 1)
        self._reason = BLIND_REASON
        if self.level == before:
            return [(KIND_SAME, {"level": label(before), "held": held, "values": {}, "bottom": True})]
        return [(KIND_DOWN, {"from": label(before), "to": label(self.level), "letters": self._brake_letters,
                             "reasons": [BLIND_REASON], "held": held, "values": {}})]

    def _heavy(self, quiet: dict, ref: Reference) -> List[str]:
        return heavy_without_us(quiet, self._settings, self._day_now(), strict=self.daytime, ref=ref)

    def _while_running(self, sample: dict) -> List[Tuple[str, dict]]:
        if self.aside is not None:
            if self._heavy(summarize([sample], min_ops=MIN_OPS), self._before):
                self._eased = 0
            else:
                self._eased += 1
                if self._eased >= EASE_SAMPLES:
                    return self._back_from_aside()
        if (sample.get("memory") or 0.0) < loadtest.MEMORY_PERCENT:
            self.ref.memory = None      # 90% 아래로 내려왔다 - 다음에 넘으면 처음 넘는 것으로
        letters, reasons = check(sample, self.ref, self._settings, self._day_now(), strict=self.daytime,
                                 known=self.aside is not None)
        if not letters:
            self._flagged = []
            self._quick = 0
            self._calm = min(self._calm + 1, UP_SAMPLES)
            if self._calm >= UP_SAMPLES and self.index > 0 and self.aside is None:
                return self._step_up()
            return []
        # 한 벌 튄 것으로 쌓인 여유를 다 버리지 않는다 - 예전에는 10초마다 0.5% 만 튀어도 15분이 안 채워졌다
        self._calm = max(0, self._calm - CALM_COST)
        self._flagged.append((sample, letters))
        # 밤 · 주말의 남 D 대기 하나만으로는 3분을 본다 - 남의 배치가 제 디스크를 기다리는 것일 때가 많다
        quick = letters if self.daytime else letters.replace("d", "")
        self._quick = self._quick + 1 if quick else 0
        if "m" not in letters and self._quick < BRAKE_SAMPLES and len(self._flagged) < NIGHT_BLOCKED_SAMPLES:
            return []
        # 멈춘다 - 서는 것은 `on_level` 이 공유 값을 고치는 순간 (순회는 1초 안에 듣는다)
        evidence = self._flagged[-BRAKE_SAMPLES:] if self._quick or "m" in letters else self._flagged
        self._brake = [flagged for flagged, _letters in evidence]
        seen = "".join(found for _flagged, found in evidence)
        letters = "".join(letter for letter, _name in LETTERS if letter in seen)
        self._brake_letters = letters
        self._flagged = []
        self._quick = 0
        self._quiet = []
        self._recent = []
        self._blame = None
        self.state = STATE_HOLD
        self.holds += 1
        self._held_at = self._clock()
        self._since = _utc_iso()
        self._reason = ", ".join(reasons)
        brake = summarize(self._brake, min_ops=MIN_OPS)
        return [(KIND_HOLD, {"letters": letters, "reasons": reasons, "level": label(self.level),
                             "values": _values(brake, self.ref)})]

    def _waited(self) -> float:
        return self._clock() - (self._held_at if self._held_at is not None else self._clock())

    def _ours(self, window: Sequence[dict]) -> Tuple[str, List[str]]:
        """멈춘 까닭이 우리 탓인가 - 걸 때를 우리 없는 1분과 견준다. `(글자, 까닭)`, 아니면 `("", [])`."""

        quiet_ref = reference_from(window, "hold")
        brake = summarize(self._brake, min_ops=MIN_OPS)
        letters, reasons = check(brake, self.ref.merged(quiet_ref), self._settings, daytime=False,
                                 strict=self.daytime, known=True)
        ours = "".join(letter for letter in letters if letter in "rqd")
        # 쉴 때 왕복을 못 쟀다 (우리 없이는 op 가 거의 없다) - 걸 때 왕복이 걸렸으면 그 부하는 우리 것이다
        if not ours and quiet_ref.rtt is None and "r" in self._brake_letters:
            ours = "r"
        return ours, reasons

    def _while_held(self, sample: dict) -> List[Tuple[str, dict]]:
        self._recent.append(sample)
        del self._recent[:-MONITOR_SAMPLES]
        if self.state == STATE_WAIT:
            heavy = self._heavy(summarize([sample]), self.ref)
            if heavy:
                if self._waited() >= WAIT_SECONDS:
                    return self._go_aside(heavy)
                # 남의 부하가 아직 - 우리 없는 1분을 처음부터 다시 센다 (반쯤 잦아든 1분과 견주지 않게)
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
        heavy = self._heavy(quiet, self.ref) if self.aside is None else []
        if heavy:
            if self._blame is None:
                # 남이 무거운 지금의 1분과 견줘 둔다 - 잦아든 뒤의 1분과 견주면 남의 부하까지 우리 탓이 된다
                self._blame = self._ours(window)
            if not self.daytime or self._waited() >= WAIT_SECONDS:
                return self._go_aside(heavy)
            if self.state != STATE_WAIT:
                self.state = STATE_WAIT
                self._reason = ", ".join(heavy)
                self._since = _utc_iso()
                return [(KIND_WAIT, {"reasons": heavy, "level": label(self.level),
                                     "values": _values(quiet, self.ref)})]
            return []
        # 우리 없이 가볍거나, 무거워도 그것이 새 '쉴 때' 다 (밤 · 주말)
        ours, reasons = self._blame if self._blame is not None else self._ours(window)
        memory = "m" in self._brake_letters
        before = self.level
        if memory:
            # 메모리는 우리 프로세스가 쥔 채라 쉴 때로 가를 수 없다 - 한 갈래까지 바로, 이미 그 아래면 한 단계 더
            self._lower(to_one_lane=True)
        elif ours:
            self._lower()
        brake = summarize(self._brake, min_ops=MIN_OPS)
        held = self._resume(reference_from(window, "hold"))
        values = _values(brake, self.ref)
        if self.level != before:
            self._reason = ", ".join(reasons) or ("메모리" if memory else "")
            return [(KIND_DOWN, {"from": label(before), "to": label(self.level),
                                 "letters": ours or self._brake_letters, "reasons": reasons,
                                 "held": round(held, 1), "values": values})]
        bottom = bool(ours) or memory
        if bottom:
            # 더 낮출 데가 없는데 걸렸다 - 걸 때를 새 '쉴 때' 로 (30초 걷고 70초 서기를 밤새 되풀이하지 않게)
            self.ref = self.ref.merged(reference_from(self._brake, "hold"))
        self._reason = ""
        return [(KIND_SAME, {"level": label(self.level), "held": round(held, 1), "values": values,
                             "bottom": bottom})]

    def _lower(self, to_one_lane: bool = False) -> None:
        """한 단계 낮춘다 (이미 가장 낮으면 그대로)."""

        if self.aside is not None:
            lanes, threads = self.aside
            self.aside = (lanes, max(1, (threads + 1) // 2 if threads > 1 else 1))
        else:
            before = self.index
            if to_one_lane:
                one = next(index for index, step in enumerate(self.steps) if step[0] == 1)
                self.index = one if self.index < one else min(self.index + 1, len(self.steps) - 1)
            else:
                self.index = min(self.index + 1, len(self.steps) - 1)
            if self.index != before:
                self.trips.setdefault(before, []).append(self._clock())
            else:
                return
        self.steps_down += 1
        self._mark_lowest()

    def _mark_lowest(self) -> None:
        if self.level[0] * self.level[1] < self._lowest[0] * self._lowest[1]:
            self._lowest = self.level

    def _resume(self, quiet_ref: Reference) -> float:
        """선 것을 푼다 - 새 '쉴 때' 를 들이고, 쉰 시간(초)을 돌려준다."""

        held = self._waited()
        self.held_seconds += held
        self._held_at = None
        self.ref = self.ref.merged(quiet_ref)
        self.state = STATE_RUN
        self._since = _utc_iso()
        self._calm = 0
        self._quiet = []
        self._blame = None
        return held

    def _go_aside(self, heavy: List[str]) -> List[Tuple[str, dict]]:
        """남이 바쁘다 - 서서 기다리는 대신 약하게 이어 간다. 잦아들면 멈추기 전 세기로 (`_back_from_aside`)."""

        before = self.level
        if self._blame is not None and self._blame[0]:
            self._lower()       # 남의 부하에 우리 탓도 얹혀 있었다 - 돌아올 세기는 한 단계 낮게
        threads = ASIDE_THREADS_DAY if self.daytime else ASIDE_THREADS
        weak = (1, min(self.top[1], threads))
        current = self.steps[self.index]
        self.aside = weak if weak[0] * weak[1] < current[0] * current[1] else current
        self._eased = 0
        self._before = self.ref
        quiet = summarize(self._recent)
        held = self._resume(reference_from(self._recent, "hold"))
        self._mark_lowest()
        self._reason = ", ".join(heavy)
        return [(KIND_ASIDE, {"from": label(before), "to": label(self.level), "reasons": heavy,
                              "held": round(held, 1), "values": _values(quiet, self._before)})]

    def _back_from_aside(self) -> List[Tuple[str, dict]]:
        before = self.level
        self.aside = None
        self.ref = self._before
        self._flagged = []
        self._quick = 0
        self._calm = 0
        self._since = _utc_iso()
        self._reason = ""
        return [(KIND_UP, {"from": label(before), "to": label(self.level), "eased": True})]

    def _step_up(self) -> List[Tuple[str, dict]]:
        target = self.index - 1
        now = self._clock()
        recent = [at for at in self.trips.get(target, ()) if now - at < CAP_SECONDS]
        self.trips[target] = recent
        if len(recent) >= CAP_TRIPS:
            if target in self._capped:
                return []
            self._capped.add(target)
            return [(KIND_CAP, {"level": label(self.level), "to": label(self.steps[target]),
                                "trips": len(recent)})]
        self._capped.discard(target)
        before = self.index
        self.index = target
        self._calm = 0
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
                        else "쉴 때도 비슷해 남의 부하")
        elif kind == KIND_WAIT:
            logger.info("부하 안전장치 - 우리 없이도 무거워 잦아들기를 기다립니다, 길어야 %.0f분 (%s)",
                        WAIT_SECONDS / 60, ", ".join(fields["reasons"]))
        elif kind == KIND_ASIDE:
            self._apply()
            logger.info("%s%s %s -> %s (%s). 남의 부하가 3분 잦아들면 되돌립니다", ASIDE_PREFIX, mode,
                        fields["from"], fields["to"], ", ".join(fields["reasons"]))
        elif kind == KIND_UP:
            self._apply()
            logger.info("%s%s %s -> %s (%s)", UP_PREFIX, mode, fields["from"], fields["to"],
                        "남의 부하가 잦아듦" if fields.get("eased") else "15분 여유")
        elif kind == KIND_CAP:
            logger.info("부하 안전장치 - %s 은(는) 한 시간에 %d번 낮춘 세기라 그동안은 되돌리지 않습니다 (%s 그대로)",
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
        self._late: Optional[threading.Event] = None      # 아직 안 돌아온 벌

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

    def _sample(self) -> Optional[dict]:
        """한 벌. 못 쟀거나 `SAMPLE_SECONDS` 안에 안 돌아오면 None - 이 스레드가 거기 서면 세운 갈래를 다시 걸 이가
        없다. 안 돌아온 것이 있으면 새로 묻지 않는다."""

        if self._late is not None and not self._late.is_set():
            return None
        self._late = back = threading.Event()

        def ask() -> Optional[dict]:
            try:
                return self._meter.sample()
            finally:
                back.set()

        try:
            return answers.within(SAMPLE_SECONDS, ask, "부하 표본")
        except Exception as exc:
            logger.log(logging.WARNING if isinstance(exc, answers.NoAnswer) else logging.DEBUG,
                       "안전장치 한 벌을 재지 못했습니다", exc_info=True)
            return None

    def tick(self) -> None:
        sample = self._sample()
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


def read_events(data_dir: Path, days: float = 7.0, now: Optional[datetime] = None, run_id: str = "") -> List[dict]:
    """모든 장비의 기록에서 최근 `days` 일 - 오래된 것부터. `run_id` 면 그 실행의 것만."""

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
            if run_id and run_id not in line:
                continue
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
    waits: int = 0          # 남의 부하로 쉬거나 (`KIND_WAIT`) 약하게 이어 간 (`KIND_ASIDE`) 수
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
        elif kind in (KIND_WAIT, KIND_ASIDE):
            item.waits += 1
        item.top = str(event.get("top") or item.top)
        item.last = event.get("_at") or item.last
    return out


# 세기마다 돈 시간 (`usage`) 에서 선 동안의 열쇠.
HELD = "held"


@dataclass
class Usage:
    """실행 하나(또는 여럿)가 세기마다 보낸 시간 - '설정한 세기로 얼마나 돌았나' (2026-12-24).

    사용자 "평일 밤 7x16 인데 너무 안 돌아" 에 숫자로 답하는 자리다. 안전장치 기록에서 셈하므로 예전 판의
    밤들도 그대로 센다."""

    top: str = ""                      # 처음 건 세기 (여럿이면 마지막 실행의 것)
    seconds: Optional[Dict[str, float]] = None   # "4x16" -> 초, `HELD` -> 초
    full: float = 0.0                  # 건 세기 그대로 돈 초
    runs: int = 0

    def __post_init__(self):
        if self.seconds is None:
            self.seconds = {}

    @property
    def total(self) -> float:
        return sum(self.seconds.values())

    @property
    def held(self) -> float:
        return self.seconds.get(HELD, 0.0)

    @property
    def lowered(self) -> float:
        return max(0.0, self.total - self.full - self.held)

    @property
    def full_share(self) -> float:
        return self.full / self.total if self.total > 0 else 0.0

    def longest_lowered(self) -> str:
        """낮춘 세기 가운데 가장 오래 돈 것 (없으면 "")."""

        lowered = {name: spent for name, spent in self.seconds.items()
                   if name not in (HELD, self.top) and spent > 0}
        return max(lowered, key=lambda name: lowered[name]) if lowered else ""

    def add(self, other: "Usage") -> None:
        for name, spent in other.seconds.items():
            self.seconds[name] = self.seconds.get(name, 0.0) + spent
        self.full += other.full
        self.runs += other.runs
        self.top = other.top or self.top


def levels(events: Sequence[dict], run_id: str, started: datetime, ended: datetime,
           top: str = "") -> Tuple[str, List[Tuple[datetime, datetime, str]]]:
    """실행 하나의 세기를 때마다 - `(처음 건 세기, [(부터, 까지, 세기 또는 HELD), ...])`. `events` 는 `read_events` 의
    것, 시각은 시간대가 있는 것.

    기록은 바뀔 때만 있다 - 시작은 처음 건 세기, 그 뒤는 마지막 기록이 말하는 세기로 본다. 기록이 하나도
    없으면 내내 건 세기 그대로였다."""

    mine = [event for event in events
            if str(event.get("run_id") or "") == run_id and isinstance(event.get("_at"), datetime)]
    top = next((str(event["top"]) for event in mine if event.get("top")), top)
    level, since = top, started
    pieces: List[Tuple[datetime, datetime, str]] = []

    def spend(until: datetime) -> None:
        nonlocal since
        until = min(until, ended)
        if until > since:
            pieces.append((since, until, level))
            since = until

    for event in mine:
        kind = event.get("kind")
        if kind == KIND_CAP:
            continue
        spend(event["_at"])
        if kind in (KIND_HOLD, KIND_WAIT):
            level = HELD
        elif kind in (KIND_DOWN, KIND_UP, KIND_ASIDE):
            level = str(event.get("to") or level)
        elif kind == KIND_SAME:
            level = str(event.get("level") or level)
    spend(ended)
    return top, pieces


def usage(events: Sequence[dict], run_id: str, started: datetime, ended: datetime, top: str = "") -> Usage:
    """실행 하나가 세기마다 보낸 시간 (`levels` 를 더한 것)."""

    top, pieces = levels(events, run_id, started, ended, top)
    result = Usage(top=top, runs=1)
    for since, until, level in pieces:
        result.seconds[level] = result.seconds.get(level, 0.0) + (until - since).total_seconds()
    result.full = result.seconds.get(top, 0.0)
    return result


def code_token(events: Sequence[dict]) -> str:
    """오류 보고 한 줄 끝 - 낮 스캔 `Gd<멈춤>-<낮춤>-<가장 낮게>`, 밤 · 주말 스캔 `Gn…` (낮춘 적 없으면 `x`).
    기록이 없는 쪽은 없다.

    2026-12-29 까지는 둘을 섞어 `G…` 하나였다 - 낮은 1x2 에서 한 번만 낮춰도 1x1 이라 흔한 일이고 밤이 거기까지
    내려갔으면 큰일인데, 한 줄로는 어느 쪽인지 알 수 없었다."""

    tokens = []
    for letter, daytime in (("d", True), ("n", False)):
        mine = [event for event in events if (event.get("mode") == "day") is daytime]
        holds = sum(1 for event in mine if event.get("kind") == KIND_HOLD)
        downs = [str(event.get("to") or "") for event in mine if event.get("kind") == KIND_DOWN]
        if holds or downs:
            tokens.append(f"G{letter}{holds}-{len(downs)}-{min(downs, key=weight, default='') or 'x'}")
    return " ".join(tokens)


def event_text(event: dict) -> str:
    """한 줄 - `12-16 10:42 낮 멈춤 7x8 - NFS 왕복 3.2ms (쉴 때 0.6ms) [장비]`."""

    when = event.get("_at") or _at(event)
    stamp = when.astimezone().strftime("%m-%d %H:%M:%S") if when is not None else "?"
    mode = MODE_NAMES.get(str(event.get("mode") or ""), str(event.get("mode") or ""))
    kind = str(event.get("kind") or "")
    name = KIND_NAMES.get(kind, kind)
    if kind in (KIND_DOWN, KIND_UP, KIND_ASIDE):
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
