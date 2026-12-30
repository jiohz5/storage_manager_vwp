"""부하 시험 - 우리가 내놓은 스캔 세기를 실제로 잠깐씩 걸어 보고 얼마나 얹히는지 잰다 (Qt 없음).

2026-12-09 사용자 요청: "우리가 현재 부하 세기를 제공하고 있는 것들을 실기 테스트해서 얼마나
부하가 가는지, 낮과 밤을 어느 정도 세기로 해야 되는지, 실제 점유율에 어떤 문제가 생기는지
테스트하는 모드를 GUI 에 - 피드백 코드로도 남겨 줘."

## 무엇을 하나

1. **바탕** - 아무것도 걸지 않고 잰다 (남 CPU · NFS 왕복 · 남 대기). 걸었을 때와 견줄 바닥이다.
2. **세기마다** - 낮 설정, 계정 안 동시 4 · 8 · 16 · 32 (`scan_speed.PRESETS`, 볼륨 한 갈래),
   밤 · 주말 설정을 약한 것부터 정해진 초 동안 건다. 걸리는 일은 실제 스캔과 같은 순회
   (`walker.ParallelWalker` - 갈래마다 프로세스 하나, 그 안에 스레드 N)이고 **읽기만** 한다.
   3초마다 잰다: 우리 CPU(top 기준) · top 순위 · 쓰이는 CPU 중 우리 몫 · 남 CPU · NFS 왕복 ·
   남 D 대기 · 메모리, 그리고 처리량(초당 파일 · 폴더).
3. 단계 사이에 10초 쉰다 - NFS 왕복이 바탕으로 돌아오게.
4. 어느 단계가 남에게 과부하(밤 판정 - NFS 왕복 · 남 대기 · 메모리, `loadwatch.judge`)면 그보다
   센 단계는 걸지 않는다. 남이 일하는 낮에 32 를 끝까지 밀어붙이지 않게.
4-1. **볼륨 늘리기** (2026-12-09 사용자 "낮과 밤(주말 포함)에 어느 것이 적절한지 베스트 수치도").
   한 갈래 단계들에서 가장 알맞은 계정 안 스레드 수(`per_lane_workers`)를 고른 뒤, 그 스레드로
   볼륨 갈래를 2 · 4 · 8 · 16 · 볼륨 수까지 늘려 본다 (`lane_counts`). 과부하이거나 갈래를 늘려도
   15% 안 빨라지면 거기서 멈춘다. 과부하였던 단계보다 동시 요청이 많은 것은 걸지 않는다.
5. 끝에 낮 · 밤 · 주말 **베스트 수치** (`best_values` - 설정 칸 값, 속도, 지금 설정의 몇 배,
   서버의 몇 %) 와 피드백 코드 세 줄 (`SM T…` - `code_lines`, `smvwp_cli.py fb` 가 푼다).
   둘째 줄은 이 장비의 사양(`server_spec` - CPU · 메모리 · OS · NFS 옵션 · 링크)이라, 우리 CPU 가
   서버 전체(논리 CPU 모두)의 몇 % 인지 풀 때 함께 말한다 (2026-12-09 사용자 요청).

## 추천은 어떻게

- 밤: 과부하가 아닌 단계 가운데, 가장 빠른 것의 1/1.15 이상을 내는 **가장 약한** 세기.
  더 세게 걸어도 15% 안 빨라지면 서버에 얹기만 하는 것이라 (`probe.SCALING_GAIN` 과 같은 문턱).
- 낮: 위에 더해 판정이 바탕보다 나빠지지 않고(남이 이미 바쁜 것은 우리 탓이 아니다), **남이 느끼는
  것이 늘지 않은** 단계에서 (`day_fits`) - NFS 왕복(r) · 이 장비 안 NFS 줄(q) · 남 D 대기(d)가 바로 앞
  쉼보다 늘지 않고, 우리 CPU 가 서버 논리 CPU 전체의 25%(u)를 넘지 않을 때.
  2026-12-13 까지는 '우리 CPU 가 코어 하나(top 100%)를 넘지 않음' 이었다. 사용자 "top 에서 우리 PID 가
  CPU 100% 라도 서버가 느려지지는 않더라" - 논리 CPU 32 장비에서 코어 하나는 3% 다. 그 기준 탓에 실기
  T1211.2 의 낮 추천은 1x8(13.9천/초)이었고, 남에게 드러난 영향이 없던 4x8(47.9천/초 · 왕복 1.5ms, 바탕
  0.6ms · 2.6코어 = 서버의 8%)은 빠졌다.

## 지키는 것

- 읽기만 한다. 스캔 DB 에 아무것도 쓰지 않는다 - 남기는 것은 `logs/loadtest-<호스트>.json`
  (지난 시험을 창이 다시 보이게) 하나다.
- 단계마다 **아직 안 걸은 폴더부터** 걷는다 (`RootQueue`). 같은 폴더를 다시 걸으면 NFS 캐시가
  데워져 가볍게 보인다 - 그래도 모자라 되풀이했으면 그 단계에 '캐시' 를 단다.
- 상세 스캔이 돌고 있으면 걸지 않고, 도중에 시작되면 멈춘다 (섞이면 숫자가 뜻을 잃는다).
- **쉬는 동안도 잰다** (`_rest`): 쉼의 앞 1/3 은 버리고(왕복이 가라앉게) 나머지를 그 단계의 '바로 앞
  바탕' 으로 둔다. r · q · d 는 시험 첫 바탕이 아니라 이것과 견준다 - 긴 시험 동안 남의 일이 바뀌어도
  우리가 더한 것만 가린다. 그 사이 NFS op 가 `QUIET_MIN_OPS` 보다 적으면(믿을 만큼 못 잼) 첫 바탕과.
- **비상 멈춤**: 거는 동안 표본 둘이 잇달아 밤 기준 과부하(NFS 왕복 문턱 · 남 대기 문턱 · 메모리)면
  단계 끝을 기다리지 않고 바로 멈춘다 ('h', 그보다 센 단계는 걸지 않음). 세게 걸어 보는 만큼 남이
  견디는 시간을 6초 안으로.

## 깊은 시험 (`deep=True`)

2026-12-13 사용자 "낮에 더 세게 돌릴 수 있도록 부하 세기에서 면밀히 - 오래 걸려도 좋으니 스캔 세기를
다양하게, 부하도 훨씬 세게". 빠른 시험(위)은 우리가 내놓은 세기 몇 개만 건다.

- 격자: 한 갈래 4 · 8 · 16 · 32 에 더해 볼륨 갈래 2 · 4 · 8 · … · 볼륨 수 x 스레드 8 · 16 · 32 를 모두
  (`plan_steps(deep=True)`), 약한 것부터. 단계마다 90초(바꿀 수 있음), 쉼 30초.
- **두 번 잰다** (`DEEP_ROUNDS`): 첫 바퀴에서 과부하 · 끊김이 아니던 것을 같은 차례로 한 번 더. 낮에는
  남의 일이 오르내려 한 번 잰 왕복이 우연일 수 있다 (실기 7x16 이 T1211.2 6.5ms, T1211.4 1.1ms).
  합친 줄(`merge_rounds`)은 빠르기는 평균, 남에게 주는 것(왕복 · 줄 · 대기 · CPU)과 판정은 나쁜 쪽,
  문제 글자는 둘을 합친다 - 낮 추천은 두 번 다 괜찮아야 한다. 두 번이 크게 다르면 'v'.
- **한계 찾기** (`limit_counts`): 끝에 볼륨 수의 2 · 3 · 4 배 갈래(프로세스 32 까지)를 한 갈래에서
  알맞은 스레드로. 볼륨보다 많은 갈래라 **여유만 보는 세기**다 (밤 · 주말은 한 볼륨에 셋까지 - 'z', 추천에
  넣지 않음) - 파일러 · 이 장비에 여유가 얼마나 남았는지, 볼륨 하나를 여러 프로세스로 나눌 값어치가
  있는지만 본다. 과부하 · 비상 멈춤이거나 15% 안 빨라지면 거기서 멈춘다.
"""

from __future__ import annotations

import logging
import math
import os
import re
import socket
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

STEP_SECONDS_CHOICES = (20, 40, 90, 180)
DEFAULT_STEP_SECONDS = 40
BASE_MIN_SECONDS = 15
REST_SECONDS = 10
SAMPLE_SECONDS = 3.0
# 갈래 하나에 한 번에 건네는 폴더 수 - 한 단계에 다 못 걷는 넉넉한 수.
ROOTS_PER_JOB = 400
# 볼륨 늘리기에서 갈래를 몇까지 (`nightly_parallel_accounts` 의 화면 최대와 같다)
MAX_LANES = 16
LANE_STEPS = (2, 4, 8, 16)
# 계정 바로 아래 폴더가 이보다 적으면 한 층 더 내려가 나눈다 (한 단계가 한 폴더에 갇히지 않게).
MIN_ROOTS_PER_ACCOUNT = 16
# 단계 끝에 갈래를 멈춘 뒤에도 안 돌아오면 이만큼 기다리고 버린다 (NFS op 하나가 멈춘 경우 - 'x').
LANE_GRACE_SECONDS = 30.0
# 계정이 올라탄 마운트를 다시 고르는 간격 (`servermon.KEEP_TTL_SECONDS` 와 같은 1분)
MOUNTS_TTL_SECONDS = 60.0
# 갈래가 지금까지 읽은 것(파일 · 폴더 · KB)을 창에 알리는 사이 - '지금' 카드가 바로바로 움직이게.
SEEN_SECONDS = 1.0
SEEN_SLOTS = 3
SCALING_GAIN = 1.15
TOP_SHARE_PERCENT = 50.0
RTT_RISE = 2.0
RTT_RISE_MIN_MS = 1.0
BLOCKED_RISE = 1.0
MEMORY_PERCENT = 90.0
# 낮 추천 - 우리 CPU 가 서버 논리 CPU 전체의 이만큼까지 (2026-12-13, 예전 '코어 하나(100%)' 대신)
DAY_MAX_SERVER_PERCENT = 25.0
# 이 장비 안에서 NFS 요청이 보내지기 전에 기다린 시간 (mountstats 의 queue) - 우리 요청이 전송을
# 메우면 같은 장비의 남 요청도 그 뒤에 줄 선다. 바로 앞 바탕의 2배 넘게 · 1ms 넘게 늘면 'q'.
QUEUE_RISE = 2.0
QUEUE_RISE_MIN_MS = 1.0
# 쉬는 동안 잰 '바로 앞 바탕' 을 믿으려면 그 사이 계정 마운트의 NFS op 가 이만큼은
QUIET_MIN_OPS = 100
# 비상 멈춤 - 잇달아 과부하인 표본 수, NFS 왕복으로 멈추려면 그 표본(3초)의 op 수
BRAKE_SAMPLES = 2
BRAKE_MIN_OPS = 50
# 깊은 시험
DEEP_STEP_SECONDS = 90
DEEP_REST_SECONDS = 30
DEEP_ROUNDS = 2
DEEP_WORKERS = (8, 16, 32)
# 한계 찾기 - 볼륨 수의 몇 배까지, 갈래(프로세스) 상한
LIMIT_FACTORS = (2, 3, 4)
DEEP_MAX_LANES = 32
# 두 번 잰 빠르기가 평균에서 이만큼 넘게 벗어나면 'v'
VARY_RATE = 0.25
# 낮 추천에서 빼는 문제 글자 - 남이 느끼는 것(왕복 · 줄 · D 대기)과 서버 CPU 몫
DAY_BLOCKERS = "rqdu"
# 낮 스캔 비켜 세우기 (2026-12-13, `loadtest_mark`) - 매시 뜨는 낮 cron 실행만 멈추고 건다.
# `nightly_scan.TRIGGER_DAYTIME` 과 같은 말 (그 모듈을 여기서 불러들이지 않으려고 - 시험이 맞춰 본다).
DAY_TRIGGER = "daytime"
YIELD_BY = "loadtest"
YIELD_WAIT_SECONDS = 15 * 60
YIELD_POLL_SECONDS = 5.0
YIELD_ASKED, YIELD_FINISHING, YIELD_CLEAR = "asked", "finishing", "clear"
YIELD_TIMEOUT, YIELD_TAKEN = "timeout", "taken"

LEVELS = ("ok", "watch", "busy")
LEVEL_CHARS = {"ok": "o", "watch": "w", "busy": "b"}

# 단계에 다는 문제 - 글자(코드) 차례.
PROBLEMS = (
    ("r", "NFS 왕복이 바로 앞 바탕의 2배 넘게 · 1ms 넘게 (또는 문턱의 절반 넘게)"),
    ("q", "이 장비 안에서 NFS 요청이 줄 서 기다림 - 같은 장비 남의 요청도 우리 뒤에 섬"),
    ("d", "남의 프로세스가 D 상태로 더 기다림"),
    ("c", "우리 CPU 가 코어 하나(top 100%)를 넘음 - 2026-12-13 전 코드에만 (이제 낮 기준이 아님)"),
    ("u", "우리 CPU 가 서버 논리 CPU 전체의 25% 를 넘음"),
    ("t", "top 1위 - 쓰이는 CPU 의 절반 넘게 우리"),
    ("s", "더 약한 단계보다 15% 안 빨라짐 - 세게 걸어도 서버에 얹기만"),
    ("m", "메모리 90% 넘음"),
    ("l", "load 평균이 논리 CPU 수를 넘음 - top 에서 바빠 보임 (NFS 를 기다리는 스레드도 load 에 듦)"),
    ("k", "같은 폴더를 다시 걸음 - NFS 캐시가 데워져 가볍게 보일 수 있음"),
    ("x", "중간에 끊김 (멈춤 · 스캔 · 멈춘 뒤 30초 안에 안 돌아온 갈래) - 12.14.2 전 코드는 큰 폴더 하나를 읽느라 늦게 돌아온 것도"),
    ("h", "비상 멈춤 - 잇달아 과부하라 단계 끝을 기다리지 않고 멈춤"),
    ("v", "두 번 잰 값이 크게 다름 (빠르기 25% 넘게 또는 낮 판정이 갈림) - 남의 일이 오르내린 때"),
    ("z", "한계 찾기 - 볼륨보다 많은 갈래 (여유만 보고 추천에는 안 넣음)"),
)
PROBLEM_NAMES = dict(PROBLEMS)

END_DONE = "done"
END_STOPPED = "stopped"
END_BUSY = "busy"
END_SCAN = "scan"
END_ERROR = "error"
END_NO_ACCOUNTS = "no_accounts"
END_CHARS = {END_DONE: "c", END_STOPPED: "s", END_BUSY: "b", END_SCAN: "l", END_ERROR: "e",
             END_NO_ACCOUNTS: "n"}
END_NAMES = {"c": "다 걸었음", "s": "사람이 멈춤", "b": "과부하라 더 센 단계는 건너뜀",
             "l": "상세 스캔이 돌고 있어 멈춤", "e": "오류로 멈춤", "n": "켠 계정이 없어 걸지 않음"}

STEP_NAMES = {"base": "바탕", "day": "낮 설정", "preset": "계정 안 동시", "lanes": "볼륨 늘리기",
              "night": "밤 설정",
              "weekend": "주말 설정", "grid": "깊게", "limit": "한계 찾기"}


# ---------------------------------------------------------------------------
# 단계
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Step:
    key: str
    lanes: int                    # 볼륨 갈래 (0 = 바탕 - 걸지 않음)
    workers: int                  # 갈래마다 순회 스레드
    names: Tuple[str, ...] = ()   # 이 세기를 쓰는 곳 - day · preset · night · weekend

    @property
    def requests(self) -> int:
        return self.lanes * self.workers

    @property
    def label(self) -> str:
        return "바탕" if self.lanes == 0 else f"{self.lanes}x{self.workers}"

    @property
    def limit(self) -> bool:
        return "limit" in self.names


BASE_STEP = Step("base", 0, 0, ("base",))


def plan_steps(settings, volumes: int, presets: Sequence[int] = None, deep: bool = False) -> List[Step]:
    """바탕 + 우리가 내놓은 세기들 (같은 것은 한 번만), 약한 것부터. `deep` 이면 볼륨 갈래 x 스레드
    격자(`DEEP_WORKERS`)도."""

    from . import scan_speed

    presets = scan_speed.PRESETS if presets is None else presets
    volumes = max(1, int(volumes or 1))

    def lanes(value) -> int:
        return max(1, min(int(value or 1), volumes))

    wanted = [("day", lanes(getattr(settings, "daytime_parallel_volumes", 1)),
               getattr(settings, "daytime_walk_workers", 2))]
    wanted += [("preset", 1, workers) for workers in presets]
    workers = getattr(settings, "checkpoint_workers", 8)
    wanted.append(("night", lanes(getattr(settings, "nightly_parallel_accounts", 1)), workers))
    wanted.append(("weekend", lanes(getattr(settings, "weekend_parallel_accounts", 1)), workers))
    if deep:
        wanted += [("grid", count, threads) for count in lane_counts(volumes) for threads in DEEP_WORKERS]
    merged: Dict[Tuple[int, int], List[str]] = {}
    for name, count, threads in wanted:
        names = merged.setdefault((count, max(1, int(threads))), [])
        if name not in names:
            names.append(name)
    steps = [Step(f"{count}x{threads}", count, threads, tuple(names))
             for (count, threads), names in merged.items()]
    steps.sort(key=lambda step: (step.requests, step.lanes))
    return [BASE_STEP] + steps


def lane_counts(volumes: int) -> List[int]:
    """볼륨 늘리기에서 걸어 볼 갈래 수 - 2 · 4 · 8 · 16 가운데 볼륨 수 안의 것과 볼륨 수 (2 이상)."""

    cap = min(max(0, int(volumes or 0)), MAX_LANES)
    if cap < 2:
        return []
    return sorted({count for count in LANE_STEPS if count <= cap} | {cap})


def limit_counts(volumes: int) -> List[int]:
    """한계 찾기의 갈래 수 - 볼륨 수의 2 · 3 · 4 배 (프로세스 `DEEP_MAX_LANES` 까지), 볼륨 수보다 큰 것."""

    volumes = max(1, int(volumes or 1))
    counts = sorted({min(volumes * factor, DEEP_MAX_LANES) for factor in LIMIT_FACTORS})
    return [count for count in counts if count > volumes]


def estimate_seconds(steps: Sequence[Step], step_seconds: int, extra: int = 0,
                     rest_seconds: float = REST_SECONDS, rounds: int = 1) -> int:
    """바탕 + (건 단계 x 바퀴 + 덧붙는 단계) x (단계 + 쉼). 깊은 시험의 둘째 바퀴는 첫 바퀴를 다 건 셈."""

    loaded = sum(1 for step in steps if step.lanes) * max(1, int(rounds)) + max(0, int(extra))
    return base_seconds(step_seconds) + loaded * (int(step_seconds) + int(rest_seconds))


def base_seconds(step_seconds: int) -> int:
    return max(BASE_MIN_SECONDS, int(step_seconds) // 2)


# ---------------------------------------------------------------------------
# 걸을 폴더 - 아직 안 걸은 것부터
# ---------------------------------------------------------------------------

def list_dirs(path: str) -> List[str]:
    """바로 아래 폴더 (스냅샷 · 심볼릭 링크는 빼고), 이름 차례. 못 읽으면 빈 목록."""

    from . import snapshots

    found = []
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False) and not snapshots.is_snapshot_dir(entry.name):
                        found.append(entry.path)
                except OSError:
                    continue
    except OSError:
        return []
    return sorted(found)


def account_roots(path: str, lister: Callable[[str], List[str]] = list_dirs,
                  minimum: int = MIN_ROOTS_PER_ACCOUNT) -> List[str]:
    """계정 하나에서 걸을 폴더들 - 바로 아래, 적으면 한 층 더. 폴더가 없으면 계정 자신."""

    first = lister(path)
    if not first:
        return [path]
    if len(first) >= minimum:
        return first
    roots: List[str] = []
    for child in first:
        below = lister(child)
        roots += below or [child]
    return roots


class RootQueue:
    """한 볼륨의 걸을 폴더 - 계정들을 번갈아, 걸은 만큼 앞으로. 다 걸으면 처음부터 (캐시)."""

    def __init__(self, account_paths: Sequence[str],
                 lister: Callable[[str], List[str]] = list_dirs):
        self._paths = list(account_paths)
        self._lister = lister
        self._roots: Optional[List[str]] = None
        self._cursor = 0
        self.wrapped = False

    @property
    def roots(self) -> List[str]:
        if self._roots is None:
            lists = [account_roots(path, self._lister) for path in self._paths]
            merged: List[str] = []
            for index in range(max((len(items) for items in lists), default=0)):
                merged += [items[index] for items in lists if index < len(items)]
            self._roots = merged or list(self._paths)
        return self._roots

    def batch(self, count: int = ROOTS_PER_JOB) -> List[str]:
        """다음 `count` 개 - 모자라면 처음부터 되풀이해 채운다 (작은 볼륨도 단계 끝까지 걷게)."""

        roots = self.roots
        if not roots:
            return []
        return [roots[(self._cursor + offset) % len(roots)] for offset in range(max(1, count))]

    def advance(self, used: int) -> bool:
        """걸은 만큼 앞으로. 이번 걸음이 이미 걸은 폴더를 되풀이했으면 참."""

        roots = self.roots
        if not roots:
            return False
        again = self.wrapped or self._cursor + max(0, int(used)) > len(roots)
        self._cursor += max(0, int(used))
        if self._cursor >= len(roots):
            self.wrapped = True
            self._cursor %= len(roots)
        return again


# ---------------------------------------------------------------------------
# 갈래 - 볼륨 하나를 스레드 N 으로 (실제 스캔과 같은 순회, 읽기만)
# ---------------------------------------------------------------------------

@dataclass
class LaneJob:
    roots: List[str]
    workers: int
    seconds: float
    # 몇째 갈래 - 지금까지 읽은 것을 알리는 칸 (`seen_board` 의 `index * SEEN_SLOTS` 부터 셋)
    index: int = 0


@dataclass
class LaneResult:
    items: int = 0
    roots_used: int = 0
    seconds: float = 0.0
    unreadable: int = 0
    error: str = ""
    hung: bool = False
    files: int = 0
    kb: int = 0
    # 멈춤으로 나왔다 - 이 갈래가 읽은 수는 잰 값이 아니다 (단계는 '끊김')
    stopped: bool = False


def seen_board(count: int) -> list:
    """갈래마다 `(파일, 폴더, KB)` 칸 셋 - 스레드 갈래가 쓰는 판 (프로세스 갈래는 공유 배열)."""

    return [0.0] * (max(1, count) * SEEN_SLOTS)


def board_sums(board) -> Tuple[int, int, int]:
    """판의 모든 갈래 합 `(파일, 폴더, KB)`."""

    if board is None:
        return 0, 0, 0
    values = list(board)
    return tuple(int(sum(values[slot::SEEN_SLOTS])) for slot in range(SEEN_SLOTS))


def _post(board, index: int, values: Sequence[float]) -> None:
    if board is None:
        return
    base = index * SEEN_SLOTS
    try:
        for slot, value in enumerate(values):
            board[base + slot] = float(value)
    except (IndexError, TypeError):  # 판보다 갈래가 많다 - 알리기만 못 한다
        pass


def _watch_stop(stop, walk, done: threading.Event, post: Optional[Callable[[], None]] = None) -> None:
    """도는 폴더 하나를 지켜본다 - 멈춤이 서면 순회를 멈추고, 1초마다 읽은 것을 알린다."""

    last = time.monotonic()
    while not done.is_set():
        if stop is not None:
            if stop.wait(0.3):
                walk.stop()
                return
        elif done.wait(0.3):
            return
        if post is not None and time.monotonic() - last >= SEEN_SECONDS:
            last = time.monotonic()
            post()


def walk_lane(job: LaneJob, stop=None, board=None) -> LaneResult:
    """폴더를 차례로, 시간이 다 될 때까지. `stop` (Event) 이 서면 읽던 폴더를 마치고 나온다.
    `board` 가 있으면 지금까지 읽은 것(파일 · 폴더 · KB)을 1초마다 제 칸(`job.index`)에 적는다."""

    from . import snapshots, walker

    result = LaneResult()
    dirs = 0
    _post(board, job.index, (0, 0, 0))
    started = time.perf_counter()
    for root in job.roots:
        remaining = job.seconds - (time.perf_counter() - started)
        if stop is not None and stop.is_set():
            result.stopped = True
            break
        if remaining <= 0.05:
            break
        walk = walker.ParallelWalker(root, max_depth=0, workers=job.workers, timeout_seconds=remaining,
                                     exclude=snapshots.is_snapshot_dir)
        done = threading.Event()

        def post(walk=walk, done=done) -> None:
            if done.is_set():   # 이 폴더는 끝나 합에 들어갔다 - 두 번 세지 않게
                return
            files, folders, kb = walk.seen()
            _post(board, job.index, (result.files + files, dirs + folders, result.kb + kb))

        if stop is not None or board is not None:
            threading.Thread(target=_watch_stop, args=(stop, walk, done, post if board is not None else None),
                             name="smvwp-loadtest-stop", daemon=True).start()
        try:
            outcome = walk.run()
        except Exception as exc:  # 한 폴더가 이상해도 갈래는 다음 폴더로 - 까닭만 남긴다
            result.error = f"{type(exc).__name__}: {exc}"[:200]
            result.roots_used += 1
            continue
        finally:
            done.set()
        if stop is not None and stop.is_set():
            result.stopped = True
        files, folders, kb = walk.seen()
        result.files += files
        result.kb += kb
        dirs += folders
        _post(board, job.index, (result.files, dirs, result.kb))
        result.roots_used += 1
        result.items += outcome.file_count + outcome.dir_count
        result.unreadable += outcome.unreadable
        if outcome.error_message:
            result.error = outcome.error_message[:200]
    result.seconds = time.perf_counter() - started
    return result


_LANE_STOP = None
_LANE_BOARD = None


def _lane_init(stop, board=None) -> None:
    global _LANE_STOP, _LANE_BOARD
    _LANE_STOP = stop
    _LANE_BOARD = board


def _lane_entry(job: LaneJob) -> LaneResult:
    """자식 프로세스에서 - 모듈 맨 위 함수여야 한다 (spawn 이 이름으로 찾는다)."""

    return walk_lane(job, _LANE_STOP, _LANE_BOARD)


def _lane_ping(seconds: float) -> int:
    time.sleep(seconds)
    return os.getpid()


class ThreadLanes:
    """갈래를 이 프로세스의 스레드로 (시험 · 프로세스를 못 띄울 때)."""

    def __init__(self, count: int = 1):
        self.stop_event = threading.Event()
        self.board = seen_board(count)
        self._threads: List[threading.Thread] = []
        self._results: List[Optional[LaneResult]] = []

    def warm(self, count: int) -> None:
        return None

    def seen(self) -> Tuple[int, int, int]:
        """이 단계에서 지금까지 읽은 것 `(파일, 폴더, KB)` - 갈래 합."""

        return board_sums(self.board)

    def start(self, jobs: Sequence[LaneJob]) -> None:
        self.stop_event.clear()    # 앞 단계가 시간 넘김으로 끊기며 건 멈춤 - 이 단계에는 남기지 않는다
        self._results = [None] * len(jobs)
        self.board = seen_board(max(len(self.board) // SEEN_SLOTS, len(jobs)))

        def run(index: int, job: LaneJob) -> None:
            self._results[index] = walk_lane(job, self.stop_event, self.board)

        self._threads = [threading.Thread(target=run, args=(index, job), name=f"smvwp-loadtest-{index}",
                                          daemon=True) for index, job in enumerate(jobs)]
        for thread in self._threads:
            thread.start()

    def done(self) -> bool:
        return all(not thread.is_alive() for thread in self._threads)

    def results(self, timeout: float) -> List[LaneResult]:
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        return [item if item is not None else LaneResult(error="시간 안에 안 돌아옴", hung=True)
                for item in self._results]

    def stop(self) -> None:
        self.stop_event.set()

    def close(self) -> None:
        self.stop_event.set()


class ProcessLanes:
    """갈래마다 자식 프로세스 하나 (spawn - 상세 스캔의 `_run_groups_in_processes` 와 같은 꼴).

    창 프로세스의 스레드로 걸면 파이썬 코어 하나에 묶이고 창이 굳는다. 같은 프로세스 그룹이라
    우리 CPU(`procstat.our_pids`)에 함께 잡힌다."""

    def __init__(self, count: int):
        import concurrent.futures
        import multiprocessing

        self._futures_module = concurrent.futures
        context = multiprocessing.get_context("spawn")
        self.stop_event = context.Event()
        # 갈래마다 지금까지 읽은 것 - 자식이 제 칸에 적고 창이 3초마다 더해 본다 (잠금 없이: 칸마다 쓰는 이가 하나)
        self.board = context.Array("d", max(1, count) * SEEN_SLOTS, lock=False)
        self._pool = concurrent.futures.ProcessPoolExecutor(
            max_workers=max(1, count), mp_context=context, initializer=_lane_init,
            initargs=(self.stop_event, self.board))
        self._futures: list = []

    def seen(self) -> Tuple[int, int, int]:
        """이 단계에서 지금까지 읽은 것 `(파일, 폴더, KB)` - 갈래 합."""

        return board_sums(self.board)

    def warm(self, count: int) -> None:
        """미리 띄워 둔다 - 파이썬을 띄우는 CPU 가 첫 단계 숫자에 섞이지 않게."""

        futures = [self._pool.submit(_lane_ping, 0.5) for _ in range(max(1, count))]
        self._futures_module.wait(futures, timeout=120)

    def start(self, jobs: Sequence[LaneJob]) -> None:
        # 앞 단계가 시간 넘김으로 끊기며 건 멈춤을 지운다 - 안 지우면 뒤 단계의 갈래가 걸자마자 나와
        # '초당 0' 이 된다 (2026-12-10 실기 T1210.3: 1x32 가 끊긴 뒤 4x8 · 7x16 · 2x16 이 0).
        # 끊긴 갈래의 순회는 이미 멈춤을 받아 접혔고 시간도 지나 되살아나지 않는다.
        self.stop_event.clear()
        for slot in range(len(self.board)):
            self.board[slot] = 0.0
        self._futures = [self._pool.submit(_lane_entry, job) for job in jobs]

    def done(self) -> bool:
        return all(future.done() for future in self._futures)

    def results(self, timeout: float) -> List[LaneResult]:
        finished, _pending = self._futures_module.wait(self._futures, timeout=timeout)
        out = []
        for future in self._futures:
            if future not in finished:
                out.append(LaneResult(error="시간 안에 안 돌아옴", hung=True))
                continue
            try:
                out.append(future.result())
            except Exception as exc:  # 자식이 죽었다 - 그 갈래만 오류로
                out.append(LaneResult(error=f"{type(exc).__name__}: {exc}"[:200]))
        return out

    def stop(self) -> None:
        self.stop_event.set()

    def close(self) -> None:
        self.stop_event.set()
        self._pool.shutdown(wait=False, cancel_futures=True)


def default_lanes(count: int):
    """자식 프로세스로 - 못 띄우면 스레드로."""

    try:
        return ProcessLanes(count)
    except (OSError, ImportError, ValueError) as exc:
        logger.warning("부하 시험 갈래를 프로세스로 못 띄워 스레드로 겁니다: %s", exc)
        return ThreadLanes(count)


# ---------------------------------------------------------------------------
# 재기 - 몇 초마다 (`scan_now.LiveMeter` 와 같은 꼴에 남 대기 · NFS 왕복 · 메모리를 더해)
# ---------------------------------------------------------------------------

class Meter:
    """NFS 는 **계정이 올라탄 마운트만** 본다 (`use_accounts`, 1분마다 다시 고름 - automount 가 걷는 중에
    붙을 수 있다). 서버의 남 automount 에서 op 하나가 30초 걸린 것이 한 표본의 '가장 느린 마운트' 가
    되어 단계 평균을 1초로 올리고, 과부하로 판정해 센 단계를 다 건너뛰었다 (2026-12-10 실기 1x16
    'NFS 왕복 1032ms')."""

    def __init__(self, account_paths: Optional[Sequence[str]] = None):
        self._before = None
        self._accounts: Optional[List[str]] = list(account_paths) if account_paths is not None else None
        self._keep: Optional[set] = None
        self._keep_at: Optional[float] = None

    def use_accounts(self, account_paths: Sequence[str]) -> None:
        self._accounts = list(account_paths)
        self._keep_at = None

    def _account_mounts(self) -> Optional[set]:
        """계정이 올라탄 NFS 마운트 - 모르면 None (그때는 전부)."""

        if self._accounts is None:
            return None
        now = time.monotonic()
        if self._keep_at is None or now - self._keep_at >= MOUNTS_TTL_SECONDS:
            from . import paths

            try:
                self._keep = paths.account_mount_points(self._accounts)
            except Exception:  # 마운트 표를 못 읽으면 그 번은 전부
                logger.debug("계정 마운트 고르기 실패", exc_info=True)
                self._keep = None
            self._keep_at = now
        return self._keep

    def available(self) -> bool:
        from . import procstat

        return procstat.available()

    def watches_nfs(self) -> bool:
        """계정이 올라탄 NFS 마운트가 있나 (모르면 있다고) - 없으면 '쉴 때' 왕복을 잴 것이 없다 (`loadguard`)."""

        keep = self._account_mounts()
        return keep is None or bool(keep)

    def _read(self):
        from . import nfsstat, procstat

        mounts = nfsstat.read_mountstats() if nfsstat.available() else {}
        return (time.monotonic(), procstat.read_system_counters(), procstat.snapshot(), mounts)

    def prime(self) -> None:
        self._before = self._read() if self.available() else None

    def sample(self) -> Optional[dict]:
        from . import nfsstat, procstat, scan_now

        if not self.available():
            return None
        after = self._read()
        before, self._before = self._before, after
        if before is None:
            return None
        seconds = after[0] - before[0]
        if seconds <= 0:
            return None
        usage = procstat.cpu_usage(before[1], after[1])
        loads = procstat.diff(before[2], after[2], seconds, our_pids=procstat.our_pids())
        ranking = scan_now.rank_loads(loads)
        deltas = nfsstat.delta(before[3], after[3], seconds) if after[3] else {}
        keep = self._account_mounts()
        active = [item for item in deltas.values()
                  if item.total_ops > 0 and (keep is None or item.mount_point in keep)]
        # 왕복은 메타데이터 op 만으로 (`nfsstat.meta_rtt`) - 쉬는 동안 남의 큰 READ · WRITE 가 바탕을
        # 부풀려 우리가 올린 왕복을 가리지 않게. 마운트 가운데 가장 느린 것, 무게는 그 op 수.
        timed = [pair for pair in (nfsstat.meta_rtt(item) for item in active) if pair[0] is not None]
        slowest = max(timed, key=lambda pair: pair[0]) if timed else None
        # 보내기 전에 이 장비 안에서 기다린 시간 - 계정 마운트들의 op 무게 평균 (전송은 마운트들이 나눠 쓴다)
        queued = [item for item in active if item.avg_queue_ms is not None]
        queue_ops = sum(item.total_ops for item in queued)
        queue = (sum(item.avg_queue_ms * item.total_ops for item in queued) / queue_ops) if queue_ops else None
        cpus = after[1].cpu_count or 0
        ours = ranking["ours"]
        busy = usage.busy_percent
        others = None if busy is None else max(0.0, busy - (ours / cpus if cpus else 0.0))
        load = procstat.read_loadavg()
        return {
            "load1": load.one, "load5": load.five, "load15": load.fifteen,
            "seconds": round(seconds, 2), "cpu_count": cpus,
            "busy": busy, "iowait": usage.iowait_percent, "others": others,
            "ours": ours, "rank": ranking["rank"], "share": ranking["share"], "used": ranking["used"],
            "top": ranking["top"],
            "blocked_others": sum(1 for item in loads if item.state == "D" and not item.is_ours),
            "blocked_ours": sum(1 for item in loads if item.state == "D" and item.is_ours),
            "rtt": slowest[0] if slowest is not None else None,
            "rtt_ops": slowest[1] if slowest is not None else None,   # 단계 평균의 무게
            "nfs_ops": sum(item.ops_per_second for item in active),
            "queue": queue, "queue_ops": queue_ops or None,
            "memory": procstat.read_memory().used_percent,
        }


# ---------------------------------------------------------------------------
# 단계 하나의 결과
# ---------------------------------------------------------------------------

@dataclass
class StepResult:
    key: str
    lanes: int
    workers: int
    names: List[str] = field(default_factory=list)
    samples: int = 0
    seconds: float = 0.0
    items: int = 0
    rate: Optional[float] = None          # 초당 파일 · 폴더 (갈래 합)
    ours: Optional[float] = None          # top 기준 % 평균
    ours_peak: Optional[float] = None
    rank: Optional[int] = None            # top 순위 (가운데 값)
    share: Optional[float] = None         # 쓰이는 CPU 중 우리 %
    others: Optional[float] = None        # 남 CPU (서버 전체 대비 %)
    busy: Optional[float] = None
    rtt: Optional[float] = None           # NFS 왕복 ms (가장 느린 마운트) 평균
    rtt_peak: Optional[float] = None
    blocked: Optional[float] = None       # 남 D 대기 평균
    blocked_peak: Optional[int] = None
    memory: Optional[float] = None        # 가장 높을 때
    cpu_count: int = 0
    day: str = "ok"
    night: str = "ok"
    reasons: List[str] = field(default_factory=list)
    problems: str = ""
    rewalked: bool = False
    unreadable: int = 0
    cut: bool = False
    error: str = ""
    files: int = 0                        # 읽은 파일 수 (갈래 합)
    kb: int = 0                           # 읽은 파일 · 폴더의 점유 KB
    # 2026-12-13 깊은 시험과 함께 - 옛 결과 파일에는 없다
    queue: Optional[float] = None         # 이 장비 안 NFS 줄 ms (op 하나당, 계정 마운트)
    load: Optional[float] = None          # load 1분 평균
    ops: int = 0                          # 이 단계 동안 왕복을 잰 NFS op 수 (바로 앞 바탕을 믿을지)
    ref: str = ""                         # r · q · d 가 견준 바탕 - quiet(바로 앞 쉼) · base(시험 첫 바탕)
    ref_rtt: Optional[float] = None
    ref_queue: Optional[float] = None
    ref_blocked: Optional[float] = None
    braked: bool = False                  # 비상 멈춤 ('h')
    rounds: int = 1                       # 몇 번 잰 것을 합쳤나 (깊은 시험은 2)
    rates: List[float] = field(default_factory=list)   # 바퀴마다 빠르기
    rtts: List[float] = field(default_factory=list)    # 바퀴마다 NFS 왕복
    round: int = 1                        # 몇째 바퀴에 잰 것인가 (`TestResult.raw`)

    @property
    def requests(self) -> int:
        return self.lanes * self.workers

    @property
    def label(self) -> str:
        return "바탕" if self.lanes == 0 else f"{self.lanes}x{self.workers}"

    @property
    def limit(self) -> bool:
        return "limit" in (self.names or [])

    @property
    def server_share(self) -> Optional[float]:
        """우리 CPU 가 서버 논리 CPU 전체의 몇 % 인가."""

        return server_share(self.ours, self.cpu_count)

    @property
    def flags(self) -> str:
        return LEVEL_CHARS.get(self.day, "o") + LEVEL_CHARS.get(self.night, "o") + self.problems

    @classmethod
    def from_dict(cls, data: dict) -> "StepResult":
        known = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in (data or {}).items() if key in known})


def _values(samples: Sequence[dict], key: str) -> List[float]:
    return [float(sample[key]) for sample in samples if sample.get(key) is not None]


def _average(values: Sequence[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def _rtt_per_op(samples: Sequence[dict]) -> Optional[float]:
    """단계의 NFS 왕복 - 표본마다 같은 무게가 아니라 **op 수만큼** (op 하나당 평균).

    op 두 개가 지나간 3초에 하나가 30초 걸렸으면 그 표본은 1만 5천ms 다. 표본 평균이면 90초 단계가
    1초가 되고, op 무게면 그 3초의 op 두 개만큼만 센다. 무게(`rtt_ops`)가 없는 옛 표본은 표본 평균."""

    pairs = [(float(item["rtt"]), item.get("rtt_ops")) for item in samples if item.get("rtt") is not None]
    if not pairs:
        return None
    if all(ops for _rtt, ops in pairs):
        total = sum(ops for _rtt, ops in pairs)
        return sum(rtt * ops for rtt, ops in pairs) / total
    return _average([rtt for rtt, _ops in pairs])


def _queue_per_op(samples: Sequence[dict]) -> Optional[float]:
    """이 장비 안 NFS 줄 - 표본마다 op 무게로 (`_rtt_per_op` 와 같은 까닭). 무게가 없으면 표본 평균."""

    pairs = [(float(item["queue"]), item.get("queue_ops")) for item in samples if item.get("queue") is not None]
    if not pairs:
        return None
    if all(ops for _queue, ops in pairs):
        total = sum(ops for _queue, ops in pairs)
        return sum(queue * ops for queue, ops in pairs) / total
    return _average([queue for queue, _ops in pairs])


def server_share(ours, cpus) -> Optional[float]:
    """top 기준 우리 CPU %(코어 하나 = 100) 를 서버 논리 CPU 전체의 % 로."""

    if ours is None or not cpus:
        return None
    return float(ours) / float(cpus)


def heavy_for_day(ours, cpus) -> bool:
    """낮에 쓰기에 우리 CPU 가 너무 많은가 - 서버 논리 CPU 전체의 `DAY_MAX_SERVER_PERCENT` 넘게."""

    share = server_share(ours, cpus)
    return share is not None and share > DAY_MAX_SERVER_PERCENT


def reference(baseline: Optional["StepResult"], quiet: Optional["StepResult"]
              ) -> Tuple[str, Optional[float], Optional[float], Optional[float]]:
    """r · q · d 가 견줄 바탕 - `(어디, 왕복, 줄, 남 D 대기)`. 바로 앞 쉼을 믿을 만큼 쟀으면 그것,
    아니면 시험 첫 바탕."""

    if quiet is not None and quiet.samples >= 2 and quiet.rtt is not None and quiet.ops >= QUIET_MIN_OPS:
        return "quiet", quiet.rtt, quiet.queue, quiet.blocked
    if baseline is not None:
        return "base", baseline.rtt, baseline.queue, baseline.blocked
    return "", None, None, None


def overloaded(settings, sample: dict) -> bool:
    """비상 멈춤에 셀 표본인가 - 밤 기준 과부하. op 가 `BRAKE_MIN_OPS` 보다 적은 표본의 왕복은 빼고
    본다 (op 두 개 중 하나가 30초 걸린 표본 하나로 멈추지 않게 - 2026-12-10 'NFS 왕복 1032ms')."""

    rtt = sample.get("rtt")
    if rtt is not None and (sample.get("rtt_ops") or 0) < BRAKE_MIN_OPS:
        rtt = None
    verdict = _judge(settings, sample.get("others"), sample.get("blocked_others"), rtt, sample.get("memory"),
                     night=True)
    return verdict.level == "busy"


def _median(values: Sequence[float]) -> Optional[int]:
    if not values:
        return None
    ordered = sorted(values)
    return int(round(ordered[len(ordered) // 2]))


def _judge(settings, others, blocked, rtt, memory, night: bool):
    from . import loadwatch

    view = SimpleNamespace(
        others_cpu_percent=others,
        blocked_others=None if blocked is None else round(blocked, 1),
        mounts=[SimpleNamespace(avg_rtt_ms=rtt, ops_per_second=0.0)] if rtt is not None else [],
        memory_used_percent=memory,
    )
    return loadwatch.judge(view, settings, night=night)


def judge_sample(settings, sample: dict) -> Tuple[str, str, List[str]]:
    """몇 초마다 잰 한 벌을 낮 · 밤 판정으로 - `(낮, 밤, 까닭들)`. '지금' 카드가 단계 끝을 기다리지 않게."""

    values = (sample.get("others"), sample.get("blocked_others"), sample.get("rtt"), sample.get("memory"))
    day = _judge(settings, *values, night=False)
    night = _judge(settings, *values, night=True)
    return day.level, night.level, list(dict.fromkeys(day.reasons + night.reasons))


def summarize_step(step: Step, samples: Sequence[dict], lanes: Sequence[LaneResult], settings,
                   baseline: Optional[StepResult] = None, best_rate: Optional[float] = None,
                   rewalked: bool = False, cut: bool = False, quiet: Optional[StepResult] = None,
                   braked: bool = False, at_end: Optional[Tuple[int, float]] = None) -> StepResult:
    """몇 초마다 잰 것과 갈래 결과를 한 줄로 - 평균 · 가장 높을 때 · 판정 · 문제 글자. `quiet` 는 이
    단계 바로 앞 쉼에서 잰 것 (r · q · d 가 견줄 바탕 - `reference`), `braked` 는 비상 멈춤.

    `at_end` 는 단계 끝에 갈래 판에서 읽은 `(항목 수, 걸고 지난 초)` - 있으면 빠르기는 이것으로 잰다.
    그때 우리가 갈래를 멈췄으므로 갈래의 '멈춤으로 나옴' 은 끊김이 아니다. 예전에는 갈래가 끝을
    스스로 알아 읽던 폴더를 마치고 돌아오기를 30초까지 기다렸고, 큰 폴더 하나에 늦으면 단계가
    '끊김' 이 되어 베스트에서 빠졌다 (2026-12-14 실기 T1214.1 - 7갈래 · 32스레드 단계 모두)."""

    ours, rtts, blocked = _values(samples, "ours"), _values(samples, "rtt"), _values(samples, "blocked_others")
    memory = _values(samples, "memory")
    result = StepResult(
        key=step.key, lanes=step.lanes, workers=step.workers, names=list(step.names),
        samples=len(samples), seconds=round(sum(_values(samples, "seconds")), 1),
        ours=_average(ours), ours_peak=max(ours) if ours else None,
        rank=_median(_values(samples, "rank")), share=_average(_values(samples, "share")),
        others=_average(_values(samples, "others")), busy=_average(_values(samples, "busy")),
        rtt=_rtt_per_op(samples), rtt_peak=max(rtts) if rtts else None,
        blocked=_average(blocked), blocked_peak=int(max(blocked)) if blocked else None,
        memory=max(memory) if memory else None,
        cpu_count=int(max(_values(samples, "cpu_count"), default=0)),
        rewalked=rewalked, cut=cut or braked, braked=braked,
        queue=_queue_per_op(samples), load=_average(_values(samples, "load1")),
        ops=int(sum(_values(samples, "rtt_ops"))),
    )
    if step.lanes:
        result.ref, result.ref_rtt, result.ref_queue, result.ref_blocked = reference(baseline, quiet)
    if step.lanes:
        result.items = sum(lane.items for lane in lanes)
        result.files = sum(lane.files for lane in lanes)
        result.kb = sum(lane.kb for lane in lanes)
        result.unreadable = sum(lane.unreadable for lane in lanes)
        lane_seconds = max((lane.seconds for lane in lanes), default=0.0)
        result.rate = result.items / lane_seconds if lane_seconds > 0 else None
        if at_end is not None and at_end[0] > 0 and at_end[1] > 0:
            result.rate = at_end[0] / at_end[1]
        errors = [lane.error for lane in lanes if lane.error]
        result.error = errors[0] if errors else ""
        result.cut = result.cut or any(lane.hung or (lane.stopped and at_end is None) for lane in lanes)
    day = _judge(settings, result.others, result.blocked, result.rtt, result.memory, night=False)
    night = _judge(settings, result.others, result.blocked, result.rtt, result.memory, night=True)
    result.day, result.night = day.level, night.level
    result.reasons = list(dict.fromkeys(day.reasons + night.reasons))
    if result.braked:
        # 잇달아 과부하라 멈췄다 - 끊긴 단계의 평균이 낮아 보여도 이 세기는 과부하다
        result.day = result.night = "busy"
        result.reasons.append("비상 멈춤")
    if result.rate:
        result.rates = [result.rate]
    if result.rtt is not None:
        result.rtts = [result.rtt]
    result.problems = problem_letters(result, settings, baseline, best_rate)
    return result


def best_rate_below(steps: Sequence[StepResult], requests: int) -> Optional[float]:
    """`requests`(갈래 x 스레드)보다 **약하게** 건 단계 가운데 가장 빠른 것. 's'(세게 걸어도 15% 안
    빨라짐)가 견줄 값이다. 걸어 본 차례로 견주지 않는다 - 볼륨 늘리기는 밤 설정 뒤에 걸려 더 약한
    단계가 뒤에 온다 (2026-12-11 실기 T1210.5: 4x8 · 7x16 뒤의 2x16 에 's'). 끊긴 단계는 빼고."""

    rates = [step.rate for step in steps
             if step.lanes and step.rate and not step.cut and step.lanes * step.workers < requests]
    return max(rates) if rates else None


def problem_letters(result: StepResult, settings, baseline: Optional[StepResult],
                    best_rate: Optional[float]) -> str:
    """r · q · d 는 바로 앞 바탕(`result.ref_*`, 없으면 시험 첫 바탕)과 견준다."""

    letters = []
    rtt_limit = float(getattr(settings, "daytime_max_nfs_rtt_ms", 20) or 20)
    use_ref = bool(result.ref)
    base_rtt = result.ref_rtt if use_ref else (baseline.rtt if baseline is not None else None)
    if result.lanes and result.rtt is not None:
        risen = base_rtt is not None and result.rtt >= max(base_rtt * RTT_RISE, base_rtt + RTT_RISE_MIN_MS)
        if risen or result.rtt >= rtt_limit / 2:
            letters.append("r")
    base_queue = (result.ref_queue if use_ref else (baseline.queue if baseline is not None else None)) or 0.0
    if (result.lanes and result.queue is not None
            and result.queue >= max(base_queue * QUEUE_RISE, base_queue + QUEUE_RISE_MIN_MS)):
        letters.append("q")
    base_blocked = (result.ref_blocked if use_ref else (baseline.blocked if baseline is not None else None)) or 0.0
    if result.lanes and result.blocked is not None and result.blocked >= base_blocked + BLOCKED_RISE:
        letters.append("d")
    if result.lanes and heavy_for_day(result.ours, result.cpu_count):
        letters.append("u")
    if result.lanes and result.rank == 1 and (result.share or 0) >= TOP_SHARE_PERCENT:
        letters.append("t")
    if result.lanes and best_rate and result.rate is not None and result.rate < best_rate * SCALING_GAIN:
        letters.append("s")
    if result.memory is not None and result.memory >= MEMORY_PERCENT:
        letters.append("m")
    if result.lanes and result.load is not None and result.cpu_count and result.load >= result.cpu_count:
        letters.append("l")
    if result.rewalked:
        letters.append("k")
    if result.cut:
        letters.append("x")
    if result.braked:
        letters.append("h")
    if result.limit:
        letters.append("z")
    return "".join(letters)


def _ordered(letters) -> str:
    """문제 글자를 `PROBLEMS` 차례로 (두 바퀴를 합칠 때)."""

    wanted = set(letters)
    return "".join(letter for letter, _name in PROBLEMS if letter in wanted)


def day_fits(step: StepResult) -> bool:
    """낮에 써도 되나 - 남이 느끼는 것(r · q · d)이 늘지 않고 서버 CPU 몫(u)이 넘지 않았다."""

    return not any(letter in (step.problems or "") for letter in DAY_BLOCKERS)


def merge_rounds(first: StepResult, again: StepResult) -> StepResult:
    """같은 세기를 두 번 잰 것을 한 줄로 - 빠르기는 평균, 남에게 주는 것(CPU · 왕복 · 줄 · 대기 ·
    메모리 · load)과 판정은 나쁜 쪽, 문제 글자는 합친 것. 두 번이 크게 다르면 'v'."""

    from dataclasses import replace

    def worse(a, b):
        values = [value for value in (a, b) if value is not None]
        return max(values) if values else None

    order = {level: index for index, level in enumerate(LEVELS)}
    merged = replace(first, names=list(first.names), reasons=list(dict.fromkeys(first.reasons + again.reasons)))
    merged.rates = list(first.rates or ([first.rate] if first.rate else [])) + list(
        again.rates or ([again.rate] if again.rate else []))
    merged.rtts = list(first.rtts or ([first.rtt] if first.rtt is not None else [])) + list(
        again.rtts or ([again.rtt] if again.rtt is not None else []))
    merged.rate = sum(merged.rates) / len(merged.rates) if merged.rates else None
    for name in ("ours", "ours_peak", "others", "busy", "rtt", "rtt_peak", "blocked", "blocked_peak",
                 "memory", "queue", "load", "share"):
        setattr(merged, name, worse(getattr(first, name), getattr(again, name)))
    ranks = [value for value in (first.rank, again.rank) if value]
    merged.rank = min(ranks) if ranks else None
    # 견준 바탕은 왕복이 더 나빴던 바퀴의 것 (코드의 바탕 칸이 그 왕복과 짝이 되게)
    pick = again if (again.rtt or 0) > (first.rtt or 0) else first
    merged.ref, merged.ref_rtt, merged.ref_queue, merged.ref_blocked = (
        pick.ref, pick.ref_rtt, pick.ref_queue, pick.ref_blocked)
    merged.day = max(first.day, again.day, key=lambda level: order.get(level, 0))
    merged.night = max(first.night, again.night, key=lambda level: order.get(level, 0))
    merged.samples = first.samples + again.samples
    merged.seconds = round(first.seconds + again.seconds, 1)
    merged.items = first.items + again.items
    merged.files = first.files + again.files
    merged.kb = first.kb + again.kb
    merged.ops = first.ops + again.ops
    merged.unreadable = first.unreadable + again.unreadable
    merged.cpu_count = max(first.cpu_count, again.cpu_count)
    merged.cut = first.cut or again.cut
    merged.braked = first.braked or again.braked
    merged.rewalked = first.rewalked or again.rewalked
    merged.error = first.error or again.error
    merged.rounds = first.rounds + again.rounds
    merged.round = 0
    letters = set(first.problems) | set(again.problems)
    if first.rate and again.rate and merged.rate:
        if max(abs(first.rate - merged.rate), abs(again.rate - merged.rate)) > merged.rate * VARY_RATE:
            letters.add("v")
    if day_fits(first) != day_fits(again):
        letters.add("v")
    merged.problems = _ordered(letters)
    return merged


def recommend(steps: Sequence[StepResult], baseline: Optional[StepResult]
              ) -> Tuple[Optional[StepResult], Optional[StepResult]]:
    """(낮, 밤) - 그 안에서 가장 빠른 것의 1/1.15 이상을 내는 가장 약한 세기."""

    order = {level: index for index, level in enumerate(LEVELS)}
    base_level = order.get(baseline.night, 0) if baseline is not None else 0
    # 한계 찾기(볼륨보다 많은 갈래)는 여유만 보고 추천에는 넣지 않는다 (밤 · 주말은 한 볼륨에 셋까지 함께 돈다)
    measured = [step for step in steps if step.lanes and step.rate and not step.cut and not step.limit]
    night = [step for step in measured if step.night != "busy"]
    day = [step for step in night if order.get(step.night, 0) <= base_level and day_fits(step)]

    def pick(candidates):
        if not candidates:
            return None
        best = max(step.rate for step in candidates)
        enough = [step for step in candidates if step.rate >= best / SCALING_GAIN]
        return min(enough, key=lambda step: (step.requests, step.lanes))

    return pick(day), pick(night)


def _weakest_fast(candidates):
    if not candidates:
        return None
    best = max(step.rate for step in candidates)
    enough = [step for step in candidates if step.rate >= best / SCALING_GAIN]
    return min(enough, key=lambda step: (step.requests, step.lanes))


def per_lane_workers(steps: Sequence[StepResult]) -> Optional[int]:
    """한 갈래로 건 단계 가운데 밤에 과부하가 아니고, 가장 빠른 것의 1/1.15 이상인 가장 적은 스레드."""

    chosen = _weakest_fast([step for step in steps if step.lanes == 1 and step.rate and not step.cut
                            and step.night != "busy" and not step.limit])
    return chosen.workers if chosen is not None else None


PERIODS = ("day", "night", "weekend")
PERIOD_NAMES = {"day": "낮", "night": "밤", "weekend": "주말 · 공휴일"}
# 기간마다 설정 칸 - 갈래 수, 계정 안 스레드 (계정 안 스레드는 밤 · 주말이 한 칸을 같이 쓴다)
PERIOD_SETTINGS = {"day": ("daytime_parallel_volumes", "daytime_walk_workers"),
                   "night": ("nightly_parallel_accounts", "checkpoint_workers"),
                   "weekend": ("weekend_parallel_accounts", "checkpoint_workers")}


@dataclass
class Best:
    """한 기간의 베스트 수치 - 고른 단계와, 시험 때 그 기간 설정으로 건 단계(있으면)."""

    period: str
    step: Optional[StepResult] = None
    current_key: str = ""
    current: Optional[StepResult] = None
    current_skipped: bool = False     # 지금 설정은 과부하 뒤라 걸지 않았다

    @property
    def same(self) -> bool:
        return self.step is not None and self.step.key == self.current_key

    @property
    def gain(self) -> Optional[float]:
        """고른 세기가 지금 설정보다 몇 배 빠른가 (지금 설정이 안 걸렸으면 None)."""

        if self.step is None or self.current is None or not self.step.rate or not self.current.rate:
            return None
        return self.step.rate / self.current.rate

    def values(self) -> Dict[str, int]:
        if self.step is None:
            return {}
        lanes_name, workers_name = PERIOD_SETTINGS[self.period]
        return {lanes_name: self.step.lanes, workers_name: self.step.workers}


def best_values(result) -> List[Best]:
    """낮 · 밤 · 주말의 베스트 수치. 주말 · 공휴일은 밤과 같은 기준(남에게 주는 영향만)이라 밤과 같은
    세기 - 지금 주말 설정과 견주는 것만 다르다."""

    by_key = {step.key: step for step in result.steps}
    out = []
    for period in PERIODS:
        step = result.pick("day" if period == "day" else "night")
        current_key = (result.current or {}).get(period, "")
        out.append(Best(period, step, current_key, by_key.get(current_key),
                        current_skipped=current_key in (result.skipped or [])))
    return out


def setting_values(result) -> Dict[str, int]:
    """베스트 수치를 설정 칸 이름으로 - 세기 창에 채울 것."""

    values: Dict[str, int] = {}
    if result is None:
        return values
    for best in best_values(result):
        values.update(best.values())
    return values


# ---------------------------------------------------------------------------
# 시험 한 번의 결과 - 코드 세 줄, 파일
# ---------------------------------------------------------------------------

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def started_local(started_at: str) -> Optional[datetime]:
    """시험을 건 때를 이 장비의 시각으로 - 모르면 None."""

    if not started_at:
        return None
    try:
        when = datetime.fromisoformat(started_at)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone()


WEEKDAYS = "월화수목금토일"


def _num(value, digits: int = 1) -> str:
    """코드 칸 - 없으면 x, 100 넘으면 정수, 아니면 소수 한 자리(.0 은 뗀다)."""

    if value is None:
        return "x"
    value = float(value)
    if abs(value) >= 100:
        return f"{value:.0f}"
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _rate(value) -> str:
    """초당 항목 -> 천 단위 (작으면 두 자리)."""

    if value is None:
        return "x"
    thousands = float(value) / 1000.0
    return _num(thousands, 2 if thousands < 1 else 1)


def _trimmed(fields: List[str], keep: int) -> List[str]:
    """뒤에 덧붙인 칸 가운데 모르는 것(x)은 끝에서부터 뗀다 - 옛 결과의 코드가 예전 그대로 나오게."""

    while len(fields) > keep and fields[-1] == "x":
        fields.pop()
    return fields


def step_fields(step: StepResult) -> str:
    """`1x8-2.3-85-2-40-3.1-0-0.02-9-0.6` - 세기 · 처리량(천/초) · 우리 CPU% · top 순위 · 몫% · NFS ms ·
    남 대기, (2026-12-13 부터) 이 장비 안 NFS 줄 ms · load · 견준 바탕 왕복 ms."""

    fields = [f"{step.lanes}x{step.workers}", _rate(step.rate), _num(step.ours, 0),
              _num(step.rank, 0), _num(step.share, 0), _num(step.rtt), _num(step.blocked),
              _num(step.queue, 2), _num(step.load, 0), _num(step.ref_rtt)]
    return "-".join(_trimmed(fields, 7))


def _fixed(value, digits: int = 1, unit: str = "") -> str:
    return "?" if value is None else f"{float(value):.{digits}f}{unit}"


def step_detail(step: StepResult) -> str:
    """'자세히 복사' 의 단계 한 줄 - 코드 칸(`step_fields`)이 줄인 것까지 이름을 붙여 모두."""

    head = step.label
    names = [STEP_NAMES.get(name, name) for name in step.names or [] if name != "base"]
    if names:
        head += f" [{', '.join(names)}]"
    parts = [head]
    if step.rate is not None:
        parts.append(f"초당 {step.rate:,.0f}")
    if step.ours is not None:
        share = step.server_share
        parts.append(f"우리 CPU {step.ours:.0f}%"
                     + (f" (최고 {step.ours_peak:.0f}%)" if step.ours_peak is not None else "")
                     + (f" = 서버 {share:.1f}%" if share is not None else ""))
    if step.rank is not None:
        parts.append(f"top {step.rank}위 · 쓰이는 CPU 중 {_fixed(step.share, 0)}%")
    if step.others is not None:
        parts.append(f"남 CPU {step.others:.0f}%" + (f" · 서버 바쁨 {step.busy:.0f}%" if step.busy is not None else ""))
    if step.rtt is not None:
        extra = [f"최고 {step.rtt_peak:.1f}"] if step.rtt_peak is not None else []
        if step.lanes and step.ref_rtt is not None:
            extra.append(f"바탕 {step.ref_rtt:.2f} ({step.ref or '?'})")
        extra.append(f"op {step.ops}")
        parts.append(f"NFS 왕복 {step.rtt:.2f}ms ({', '.join(extra)})")
    if step.queue is not None:
        parts.append(f"NFS 줄 {step.queue:.2f}ms"
                     + (f" (바탕 {step.ref_queue:.2f})" if step.lanes and step.ref_queue is not None else ""))
    if step.blocked is not None:
        extra = [f"최고 {step.blocked_peak}"] if step.blocked_peak is not None else []
        if step.lanes and step.ref_blocked is not None:
            extra.append(f"바탕 {step.ref_blocked:.1f}")
        parts.append(f"남 D 대기 {step.blocked:.1f}" + (f" ({', '.join(extra)})" if extra else ""))
    if step.load is not None:
        parts.append(f"load {step.load:.0f}/{step.cpu_count or '?'}")
    if step.memory is not None:
        parts.append(f"메모리 {step.memory:.0f}%")
    parts.append(f"판정 낮 {LEVEL_NAMES.get(LEVEL_CHARS.get(step.day, 'o'), step.day)}"
                 f" · 밤 {LEVEL_NAMES.get(LEVEL_CHARS.get(step.night, 'o'), step.night)}")
    if step.problems:
        parts.append(f"문제 {step.problems}")
    if step.files or step.kb:
        parts.append(f"파일 {step.files:,} · {step.kb / 1024 / 1024:.1f}GB")
    parts.append(f"{step.seconds:.0f}초 · 표본 {step.samples}")
    if step.rounds > 1:
        parts.append(f"{step.rounds}바퀴 빠르기 " + "/".join(f"{rate:,.0f}" for rate in step.rates)
                     + " · 왕복 " + "/".join(f"{rtt:.2f}" for rtt in step.rtts))
    if step.unreadable:
        parts.append(f"못 읽음 {step.unreadable}")
    if step.error:
        parts.append(f"오류 {step.error}")
    if step.reasons:
        parts.append(f"까닭: {', '.join(step.reasons)}")
    return " · ".join(parts)


@dataclass
class TestResult:
    started_at: str = ""
    host: str = ""
    version: str = ""
    cores: int = 0
    volumes: int = 0
    accounts: int = 0
    step_seconds: int = DEFAULT_STEP_SECONDS
    engine: str = "python"
    processes: bool = True
    planned: List[str] = field(default_factory=list)
    baseline: Optional[StepResult] = None
    steps: List[StepResult] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    end: str = END_DONE
    error: str = ""
    day: Optional[str] = None
    night: Optional[str] = None
    finished_at: str = ""
    # `server_spec.ServerSpec.to_dict()` - 옛 결과 파일에는 없다 (그때는 사양 줄을 빼고 두 줄).
    spec: Optional[dict] = None
    # 시험 때 기간마다 설정 세기 (`{"day": "1x2", "night": "3x8", "weekend": "3x8"}`) - 베스트와 견준다
    current: Dict[str, str] = field(default_factory=dict)
    # 깊은 시험 (2026-12-13) - 몇 바퀴, 바퀴마다 잰 그대로 (`steps` 는 두 바퀴를 합친 줄)
    deep: bool = False
    rounds: int = 1
    raw: List[StepResult] = field(default_factory=list)

    def pick(self, which: str) -> Optional[StepResult]:
        key = self.day if which == "day" else self.night
        return next((step for step in self.steps if step.key == key), None) if key else None

    def server(self):
        from . import server_spec

        return server_spec.ServerSpec.from_dict(self.spec)

    def code_lines(self, version_code: Optional[str] = None) -> List[str]:
        """`SM T1209.9 A… B… D… N… R…` (먼저 볼 줄), `SM T1209.9 H… F…` (이 장비 사양 - 있으면),
        단계마다 한 칸씩 마지막 줄."""

        if version_code is None:
            from . import feedback

            version_code = feedback.version_code(self.version) if self.version else feedback.version_code()
        head = f"SM T{version_code}"
        base = self.baseline
        engine = "d" if self.engine == "du" else "p"
        machine = f"A{self.cores}-{self.volumes}-{self.step_seconds}-{engine}{1 if self.processes else 0}"
        if self.deep:
            machine += f"-g{self.rounds}"
        when = started_local(self.started_at)
        if when is not None:
            # 건 요일(1=월 … 7=일) · 시 - 낮에 건 시험인지 (낮 베스트는 남이 일하는 낮에 재야 뜻이 있다)
            machine += f"-t{when.isoweekday()}{when.hour:02d}"
        first = [head, machine]
        if base is not None:
            first.append("B" + "-".join(_trimmed([_num(base.others, 0), _num(base.rtt), _num(base.blocked),
                                                  _num(base.ours, 0), _num(base.queue, 2), _num(base.load, 0)],
                                                 4)))
        for letter, which in (("D", "day"), ("N", "night")):
            chosen = self.pick(which)
            first.append(letter + (step_fields(chosen) if chosen else "0"))
        if self.current:
            bests = best_values(self)
            first.append("S" + "-".join([best.current_key or "x" for best in bests]
                                         + [_num(best.gain) for best in bests]))
        first.append(f"R{END_CHARS.get(self.end, 'e')}-{len(self.steps)}-{len(self.planned)}")
        steps = [head] + [f"{step_fields(step)}-{step.flags}" for step in self.steps]
        lines = [" ".join(first)]
        server = self.server()
        if server is not None:
            from . import server_spec

            lines.append(" ".join([head] + server_spec.code_fields(server)))
        lines.append(" ".join(steps))
        return lines

    def detail_lines(self, version_code: Optional[str] = None, work: Optional[Workload] = None,
                     night_hours: float = 8.0) -> List[str]:
        """부하 시험 창의 '자세히 복사' (2026-12-16 사용자 "부하 내역 복사에 좀 더 자세한 복사 버튼도") - 코드 세
        줄은 칸마다 숫자 몇 개로 줄였다. 여기는 단계마다 잰 것을 이름을 붙여 모두, 베스트 · 지금 설정, 바퀴마다
        그대로 (깊은 시험), 나온 문제 글자의 뜻."""

        codes = self.code_lines(version_code)
        when = started_local(self.started_at)
        until = started_local(self.finished_at)
        span = (when.strftime("%Y-%m-%d") + f"({WEEKDAYS[when.weekday()]}) " + when.strftime("%H:%M")
                if when is not None else "?")
        if until is not None:
            span += until.strftime(" ~ %H:%M")
        kind = f"깊은 시험 {self.rounds}바퀴" if self.deep else "시험"
        lines = [f"{codes[0].split(' ')[0]} {codes[0].split(' ')[1]} 자세히 · {self.host or '?'} · {span} · {kind}"
                 f" · 단계 {self.step_seconds}초 · 갈래 {'프로세스' if self.processes else '스레드'}"
                 f" · 엔진 {self.engine} · 논리 CPU {self.cores} · 볼륨 {self.volumes} · 계정 {self.accounts}"
                 + (f" · 판 {self.version}" if self.version else "")]
        lines.append("== 코드")
        lines += codes
        end = END_NAMES.get(END_CHARS.get(self.end, "e"), self.end)
        lines.append(f"끝: {end} · 단계 {len(self.steps)}/{len(self.planned)}"
                     + (f" · 건너뜀 {', '.join(self.skipped)}" if self.skipped else "")
                     + (f" · 오류 {self.error}" if self.error else ""))
        if self.current:
            lines.append("지금 설정: " + " · ".join(f"{PERIOD_NAMES.get(period, period)} {key}"
                                               for period, key in self.current.items()))
        for best in best_values(self):
            if best.step is None:
                lines.append(f"베스트 {PERIOD_NAMES[best.period]}: 없음")
                continue
            gain = best.gain
            lines.append(f"베스트 {PERIOD_NAMES[best.period]}: {best.step.label}"
                         + (f" (초당 {best.step.rate:,.0f})" if best.step.rate else "")
                         + (" - 지금 설정과 같음" if best.same else "")
                         + (f" - 지금 설정({best.current_key})의 {gain:.1f}배" if gain and not best.same else "")
                         + (" - 지금 설정은 과부하 뒤라 걸지 않음" if best.current_skipped else ""))
        if self.baseline is not None:
            lines.append("바탕: " + step_detail(self.baseline))
        lines.append("== 단계마다")
        lines += [step_detail(step) for step in self.steps]
        if work is not None:
            lines.append("== 이 세기로 등록 계정 한 바퀴 (예상)")
            lines.append(workload_text(work))
            for step in self.steps:
                text = pass_text(pass_seconds(step, work), night_hours)
                if text:
                    lines.append(f"{step.label}: {text}")
        if self.raw:
            lines.append("== 바퀴마다 그대로")
            lines += [f"{step.round}바퀴 " + step_detail(step) for step in self.raw]
        used = _ordered("".join(step.problems for step in list(self.steps) + list(self.raw)))
        if used:
            lines.append("== 문제 글자")
            lines += [f"{letter} = {PROBLEM_NAMES[letter]}" for letter in used]
        return lines

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TestResult":
        known = {item.name for item in fields(cls)}
        values = {key: value for key, value in (data or {}).items() if key in known}
        if values.get("baseline"):
            values["baseline"] = StepResult.from_dict(values["baseline"])
        values["steps"] = [StepResult.from_dict(item) for item in values.get("steps") or []]
        values["raw"] = [StepResult.from_dict(item) for item in values.get("raw") or []]
        return cls(**values)


def result_path(data_dir: Path, host: Optional[str] = None) -> Path:
    host = host or socket.gethostname().split(".")[0] or "host"
    return Path(data_dir) / "logs" / f"loadtest-{host}.json"


def save(data_dir: Path, result: TestResult) -> Optional[Path]:
    from . import atomic

    path = result_path(data_dir, result.host or None)
    try:
        atomic.write_json(path, result.to_dict())
    except OSError as exc:
        logger.warning("부하 시험 결과를 남기지 못했습니다: %s", exc)
        return None
    return path


def load_last(data_dir: Path) -> Optional[TestResult]:
    """이 장비의 마지막 시험."""

    return _read_result(result_path(data_dir))


def _read_result(path: Path) -> Optional[TestResult]:
    import json

    try:
        return TestResult.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _result_files(data_dir: Path) -> List[Path]:
    try:
        return sorted((Path(data_dir) / "logs").glob("loadtest-*.json"))
    except OSError:
        return []


def load_all(data_dir: Path) -> List[TestResult]:
    """모든 장비의 마지막 시험, 새것부터 - 창을 띄운 장비와 스캔이 도는 장비가 다를 수 있다 (`read_speed`)."""

    results = [result for result in map(_read_result, _result_files(data_dir)) if result is not None]
    return sorted(results, key=lambda result: result.started_at, reverse=True)


def stamp(data_dir: Path) -> tuple:
    """시험 결과가 바뀌었나를 가릴 값 - 파일마다 이름과 고친 때."""

    marks = []
    for path in _result_files(data_dir):
        try:
            marks.append((path.name, path.stat().st_mtime_ns))
        except OSError:
            continue
    return tuple(marks)


# ---------------------------------------------------------------------------
# 시험 - 차례대로 걸고 잰다
# ---------------------------------------------------------------------------

def volume_groups(config) -> List[List[str]]:
    """켠 계정을 볼륨별로 - 계정 수가 많은 볼륨부터 (갈래 1 이 가장 넉넉한 곳을 걷게)."""

    from . import paths

    enabled = [(account.path, account.path) for account in config.accounts if account.enabled]
    if not enabled:
        return []
    groups = list(paths.group_by_volume(enabled).values())
    groups.sort(key=lambda items: -len(items))
    return groups


# ---------------------------------------------------------------------------
# 이 세기로 등록 계정 한 바퀴는 얼마나 걸리나 (2026-12-16 사용자 "부하 세기 측정할 때 내가 등록한 계정에서
# 이 세기로는 얼마나 걸릴지도 같이 예상치 제공")
# ---------------------------------------------------------------------------

@dataclass
class Workload:
    """등록 계정의 한 바퀴 일감 - 볼륨마다 파일 수 (계정마다 마지막으로 끝낸 바퀴의 주인별 합계).

    아직 한 바퀴도 못 끝낸 계정은 파일 수를 몰라 `unknown` 에 이름만 - 예상은 그만큼 짧게 나온다."""

    volumes: List[Tuple[str, int, int]] = field(default_factory=list)   # (볼륨, 파일 수, 계정 수) 큰 것부터
    unknown: List[str] = field(default_factory=list)
    backups: int = 0             # 파일 수를 아는 계정 가운데 백업 (첫 바퀴 뒤로는 바뀐 폴더만 다시 읽는다)

    @property
    def files(self) -> int:
        return sum(files for _volume, files, _count in self.volumes)

    @property
    def accounts(self) -> int:
        return sum(count for _volume, _files, count in self.volumes)


def account_files(data_dir: Path) -> Dict[str, int]:
    """계정마다 마지막으로 끝낸 바퀴의 파일 수 `{계정 id: 파일 수}` (주인별 합계 - 하드링크 빼고)."""

    from . import scan_store

    try:
        with scan_store.session(Path(data_dir)) as conn:
            rows = conn.execute(
                "SELECT owners.account_id, SUM(owners.file_count) FROM baseline_owners AS owners "
                "JOIN account_scan_state AS state ON state.account_id = owners.account_id "
                "AND state.last_completed_generation = owners.generation GROUP BY owners.account_id"
            ).fetchall()
    except Exception:  # DB 가 없거나 못 읽으면 예상 없음
        logger.debug("계정 파일 수를 읽지 못했습니다", exc_info=True)
        return {}
    return {row[0]: int(row[1] or 0) for row in rows}


def workload(data_dir: Path, config, files: Optional[Dict[str, int]] = None) -> Workload:
    """켠 계정을 볼륨으로 묶어 볼륨마다 파일 수 - 같은 볼륨은 한 갈래가 하나씩 걷는다 (`nightly_scan`)."""

    from . import health, paths

    counted = account_files(data_dir) if files is None else files
    enabled = [account for account in config.accounts if account.enabled]
    work = Workload()
    totals: Dict[str, List[int]] = {}
    for volume, accounts in paths.group_by_volume([(account, account.path) for account in enabled]).items():
        for account in accounts:
            if account.account_id not in counted:
                work.unknown.append(account.name)
                continue
            total = totals.setdefault(volume, [0, 0])
            total[0] += counted[account.account_id]
            total[1] += 1
            if health.looks_like_backup(account):
                work.backups += 1
    work.volumes = sorted(((volume, files, count) for volume, (files, count) in totals.items()),
                          key=lambda item: -item[1])
    return work


def lane_loads(volumes: Sequence[int], lanes: int) -> List[int]:
    """볼륨 일감을 갈래에 - 큰 것부터 가장 덜 찬 갈래로 (볼륨 하나는 한 갈래)."""

    loads = [0] * max(1, int(lanes))
    for files in sorted(volumes, reverse=True):
        loads[loads.index(min(loads))] += files
    return loads


def pass_seconds(step: StepResult, work: Optional[Workload]) -> Optional[float]:
    """이 단계 세기로 등록 계정 한 바퀴가 걸릴 초 - 갈래 하나의 빠르기(초당 파일)로 가장 찬 갈래를.

    모르면 None (바탕 · 읽은 파일 없음 · 파일 수를 아는 계정 없음)."""

    if work is None or not work.volumes or not step.lanes or not step.files or step.seconds <= 0:
        return None
    per_lane = step.files / step.seconds / step.lanes
    if per_lane <= 0:
        return None
    return max(lane_loads([files for _volume, files, _count in work.volumes], step.lanes)) / per_lane


def window_hours(settings) -> float:
    """밤 시간창 길이 (시간) - 22~06 이면 8."""

    start = int(getattr(settings, "detail_scan_window_start_hour", 22))
    end = int(getattr(settings, "detail_scan_window_end_hour", 6))
    return float((end - start) % 24 or 24)


def pass_text(seconds: Optional[float], night_hours: float = 8.0) -> str:
    """`한 바퀴 약 14시간 (밤 2번)` - 모르면 빈 글."""

    if seconds is None:
        return ""
    hours = seconds / 3600
    when = f"약 {hours:.0f}시간" if hours >= 10 else (f"약 {hours:.1f}시간" if hours >= 1 else
                                                   f"약 {max(1, round(seconds / 60))}분")
    nights = max(1, math.ceil(hours / night_hours)) if night_hours > 0 else 1
    return f"한 바퀴 {when} (밤 {nights}번)"


def workload_text(work: Optional[Workload]) -> str:
    """자세히 복사의 일감 한 줄."""

    if work is None:
        return "등록 계정 일감: 모름"
    text = (f"등록 계정 일감: 파일 {work.files:,}개 · 계정 {work.accounts} · 볼륨 {len(work.volumes)}"
            + (f" · 가장 큰 볼륨 {work.volumes[0][1]:,}개" if work.volumes else ""))
    if work.unknown:
        text += f" · 아직 한 바퀴 못 끝내 뺀 계정 {len(work.unknown)} ({', '.join(work.unknown[:5])})"
    if work.backups:
        text += f" · 백업 {work.backups}개는 첫 바퀴 뒤로 바뀐 폴더만 다시 읽어 이보다 짧음"
    return text


def yields(info) -> bool:
    """이 잠금의 스캔을 부하 시험이 멈추고 걸어도 되나 - 매시 뜨는 낮 cron 실행만 (다음 정시에 다시
    뜬다). 밤 실행(22시에 한 번 - 멈추면 그 밤을 잃음) · 사람이 연 스캔은 건드리지 않는다."""

    return info is not None and getattr(info, "triggered_by", "") == DAY_TRIGGER


class LoadTest:
    """`run()` 이 끝날 때까지 돈다 (창은 작업 스레드에서). `request_stop()` 은 어느 스레드에서나.

    `on_event(kind, payload)` 로 지나가는 것을 알린다 - plan · phase · sample · step · done."""

    def __init__(self, data_dir: Path, config, step_seconds: int = DEFAULT_STEP_SECONDS,
                 on_event: Optional[Callable[[str, dict], None]] = None,
                 meter=None, lanes_factory: Optional[Callable[[int], object]] = None,
                 scan_running: Optional[Callable[[], bool]] = None,
                 lister: Callable[[str], List[str]] = list_dirs,
                 clock: Callable[[], float] = time.monotonic, wait: Optional[Callable[[float], None]] = None,
                 rest_seconds: Optional[float] = None, sample_seconds: float = SAMPLE_SECONDS,
                 groups: Optional[List[List[str]]] = None, save_result: bool = True,
                 spec_reader: Optional[Callable[[List[str]], object]] = None, deep: bool = False,
                 rounds: Optional[int] = None, make_way: bool = False, mark=None):
        from . import loadtest_mark

        self._data_dir = Path(data_dir)
        self._config = config
        self.deep = bool(deep)
        self._rounds = max(1, int(rounds if rounds is not None else (DEEP_ROUNDS if self.deep else 1)))
        if rest_seconds is None:
            rest_seconds = DEEP_REST_SECONDS if self.deep else REST_SECONDS
        self.step_seconds = int(step_seconds)
        self._on_event = on_event or (lambda kind, payload: None)
        self._meter = meter if meter is not None else Meter()
        self._lanes_factory = lanes_factory or default_lanes
        self._scan_running = scan_running or self._scan_lock_held
        self._lister = lister
        self._clock = clock
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait
        self._rest_seconds = rest_seconds
        self._sample_seconds = sample_seconds
        self._groups = groups
        self._save = save_result
        self._spec_reader = spec_reader
        self._lanes = None
        self._lanes_lock = threading.Lock()
        self._last_used: List[int] = []
        self.scan_started = False
        # 매시 뜨는 낮 cron 스캔이 돌고 있으면 안전 중지를 걸고 멈추기를 기다린 뒤 건다 (사람이 고름)
        self._make_way = bool(make_way)
        # 도는 동안 데이터 폴더에 두는 표시 - 낮 cron 실행이 보고 그 시각을 건너뛴다
        self._mark = mark if mark is not None else loadtest_mark.Mark(self._data_dir, deep=self.deep,
                                                                     clock=self._clock)

    def _read_spec(self, account_paths: List[str]) -> Optional[dict]:
        from . import server_spec

        try:
            reader = self._spec_reader or server_spec.read
            spec = reader(account_paths)
            return spec.to_dict() if hasattr(spec, "to_dict") else spec
        except Exception:  # 사양을 못 읽어도 시험은 건다
            logger.debug("서버 사양 읽기 실패", exc_info=True)
            return None

    def _scan_lock_held(self) -> bool:
        from . import scan_lock

        try:
            return scan_lock.is_locked(self._data_dir)
        except OSError:
            return False

    def request_stop(self) -> None:
        self._stop.set()
        with self._lanes_lock:
            lanes = self._lanes
        if lanes is not None:
            lanes.stop()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def _emit(self, kind: str, **payload) -> None:
        self._mark.beat()
        try:
            self._on_event(kind, payload)
        except Exception:  # 화면이 닫혀도 시험은 끝까지 정리한다
            logger.debug("부하 시험 알림 실패", exc_info=True)

    def run(self) -> TestResult:
        """도는 동안 데이터 폴더에 표시를 둔다 (`loadtest_mark` - 낮 cron 스캔이 그 시각을 건너뛴다)."""

        self._mark.write()
        try:
            return self._run()
        finally:
            self._mark.clear()

    def _run(self) -> TestResult:
        from . import __version__

        settings = self._config.settings
        groups = self._groups if self._groups is not None else volume_groups(self._config)
        steps = plan_steps(settings, len(groups), deep=self.deep)
        result = TestResult(
            started_at=_utc_now(), host=socket.gethostname().split(".")[0], version=__version__,
            cores=os.cpu_count() or 0, volumes=len(groups), accounts=sum(len(items) for items in groups),
            step_seconds=self.step_seconds, engine=str(getattr(settings, "scan_engine", "python")),
            processes=bool(getattr(settings, "scan_in_processes", True)),
            planned=[step.key for step in steps[1:]], deep=self.deep, rounds=self._rounds)
        result.spec = self._read_spec([path for items in groups for path in items])
        use_accounts = getattr(self._meter, "use_accounts", None)
        if use_accounts is not None:
            use_accounts([path for items in groups for path in items])
        for step in steps[1:]:
            for name in step.names:
                if name in PERIODS:
                    result.current[name] = step.key
        extra = len(limit_counts(len(groups)) if self.deep else lane_counts(len(groups)))
        self._emit("plan", steps=steps, result=result, extra=extra,
                   seconds=estimate_seconds(steps, self.step_seconds, extra, self._rest_seconds, self._rounds))
        if not groups:
            return self._finish(result, END_NO_ACCOUNTS, steps[1:])
        if self._scan_running():
            end = self._make_way_for_day_scan() if self._make_way else END_SCAN
            if end is not None:
                return self._finish(result, end, steps[1:])
        queues = [RootQueue(paths, self._lister) for paths in groups]
        try:
            self._emit("phase", index=0, key="base", phase="prepare", seconds=0)
            pool = max([step.lanes for step in steps] + lane_counts(len(groups))
                       + (limit_counts(len(groups)) if self.deep else []))
            lanes = self._lanes_factory(pool)
            with self._lanes_lock:
                self._lanes = lanes
            if self._stop.is_set():
                lanes.stop()
            lanes.warm(pool)
            result.baseline = self._measure(0, BASE_STEP, None, base_seconds(self.step_seconds), settings)
            self._emit("step", index=0, step=result.baseline)
            busy_at = None
            skipped: List[Step] = []
            for index, step in enumerate(steps[1:], start=1):
                end, measured = self._one_step(index, step, queues, settings, result)
                if end is not None:
                    return self._finish(result, end, steps[index + (0 if measured is None else 1):])
                if measured.night == "busy":
                    busy_at, skipped = measured.requests, steps[index + 1:]
                    break
            if self.deep:
                return self._deep_tail(result, queues, settings, len(steps), len(groups), busy_at, skipped)
            # 볼륨 늘리기 - 한 갈래에서 알맞은 스레드로 갈래를 늘려 본다 (밤 · 주말 베스트를 위해)
            index = len(steps)
            for step in self._lane_steps(result, len(groups), busy_at):
                result.planned.append(step.key)
                self._emit("added", index=index, step=step)
                end, measured = self._one_step(index, step, queues, settings, result)
                if end is not None:
                    return self._finish(result, END_BUSY if busy_at is not None and end == END_DONE else end,
                                        skipped)
                if measured.night == "busy":
                    busy_at = measured.requests
                    break
                index += 1
            return self._finish(result, END_BUSY if busy_at is not None else END_DONE, skipped)
        except Exception as exc:
            logger.exception("부하 시험이 멈췄습니다")
            result.error = f"{type(exc).__name__}: {exc}"[:200]
            done = {step.key for step in result.steps}
            return self._finish(result, END_ERROR, [step for step in steps[1:] if step.key not in done])
        finally:
            with self._lanes_lock:
                lanes, self._lanes = self._lanes, None
            if lanes is not None:
                try:
                    lanes.close()
                except Exception:
                    logger.debug("부하 시험 갈래 정리 실패", exc_info=True)

    def _read_lock(self):
        from . import scan_lock

        try:
            return scan_lock.read_lock(self._data_dir)
        except OSError:
            return None

    def _make_way_for_day_scan(self) -> Optional[str]:
        """낮 cron 스캔이 잠금을 쥐었으면 안전 중지를 걸고, 멈추고 마무리(요약 · 헬스체크 · 보고서)까지
        끝나기를 기다린다 - 마무리도 스캔 DB 와 NFS 를 쓰므로 바탕에 섞이지 않게. 길이 트이면 None,
        아니면 끝 까닭 (밤 · 사람이 연 스캔이면 건드리지 않고 END_SCAN, 멈춤을 누르면 END_STOPPED).

        기다리는 동안에도 표시(`loadtest_mark`)가 있어 다음 정시의 낮 cron 은 뜨자마자 물러난다."""

        from . import cron_setup, scan_lock

        holder = self._read_lock()
        if not yields(holder):
            return END_SCAN
        scan_lock.request_stop(self._data_dir, holder.run_id, by=YIELD_BY)
        logger.info("부하 시험 - 낮 스캔(run %s)에 안전 중지를 요청했습니다", holder.run_id[:8])
        self._emit("phase", index=0, key=None, phase="yield", seconds=YIELD_WAIT_SECONDS)
        self._emit("yield", state=YIELD_ASKED, run_id=holder.run_id, waited=0.0)
        started = self._clock()
        finishing = False
        while True:
            if self._stop.is_set():
                return END_STOPPED
            waited = self._clock() - started
            if self._scan_running():
                info = self._read_lock()
                if info is not None and info.run_id != holder.run_id:
                    if not yields(info):
                        # 그사이 사람이 연 스캔 · 밤 실행이 쥐었다 - 그것은 멈추지 않는다
                        self._emit("yield", state=YIELD_TAKEN, run_id=info.run_id, waited=waited,
                                   by=info.triggered_by)
                        return END_SCAN
                    scan_lock.request_stop(self._data_dir, info.run_id, by=YIELD_BY)
                    holder, finishing = info, False
                    self._emit("yield", state=YIELD_ASKED, run_id=info.run_id, waited=waited)
            elif cron_setup.still_finishing(holder):
                if not finishing:
                    finishing = True
                    self._emit("yield", state=YIELD_FINISHING, run_id=holder.run_id, waited=waited)
            else:
                logger.info("부하 시험 - 낮 스캔이 멈췄습니다 (%.0f초 기다림)", waited)
                self._emit("yield", state=YIELD_CLEAR, run_id=holder.run_id, waited=waited)
                return None
            if waited >= YIELD_WAIT_SECONDS:
                self._emit("yield", state=YIELD_TIMEOUT, run_id=holder.run_id, waited=waited)
                return END_SCAN
            self._wait(YIELD_POLL_SECONDS)

    def _deep_tail(self, result: TestResult, queues: List[RootQueue], settings, index: int, volumes: int,
                   busy_at: Optional[int], skipped: List[Step]) -> TestResult:
        """깊은 시험의 뒤 - 둘째 바퀴(첫 바퀴에서 괜찮던 것을 같은 차례로), 그다음 한계 찾기."""

        for round_no in range(2, self._rounds + 1):
            again = [Step(item.key, item.lanes, item.workers, tuple(item.names)) for item in result.steps
                     if item.lanes and item.rate and not item.cut and item.night != "busy" and not item.limit]
            if not again:
                break
            self._emit("round", index=index, round=round_no, steps=again)
            for step in again:
                end, measured = self._one_step(index, step, queues, settings, result, round_no=round_no)
                if end is not None:
                    return self._finish(result, end, skipped)
                index += 1
                if measured.night == "busy":
                    # 둘째 바퀴에서 과부하 - 더 센 것은 다시 재지 않는다 (첫 바퀴 값만 남음)
                    busy_at = measured.requests if busy_at is None else min(busy_at, measured.requests)
                    break
        if busy_at is None:
            for step in self._limit_steps(result, volumes):
                result.planned.append(step.key)
                self._emit("added", index=index, step=step)
                end, measured = self._one_step(index, step, queues, settings, result)
                if end is not None:
                    return self._finish(result, end, skipped)
                index += 1
                if measured.night == "busy":
                    busy_at = measured.requests
                    break
        return self._finish(result, END_BUSY if busy_at is not None else END_DONE, skipped)

    def _limit_steps(self, result: TestResult, volumes: int):
        """한계 찾기 - 볼륨 수의 몇 배 갈래를 한 갈래에서 알맞은 스레드로, 하나씩 (앞의 것을 잰 뒤에)."""

        workers = per_lane_workers(result.steps)
        if workers is None:
            return
        for lanes in limit_counts(volumes):
            key = f"{lanes}x{workers}"
            if any(step.key == key for step in result.steps):
                continue
            best = best_rate_below(result.steps, lanes * workers)
            yield Step(key, lanes, workers, ("limit",))
            done = next((step for step in result.steps if step.key == key), None)
            if done is None or done.cut or not done.rate or done.night == "busy":
                return
            if best and done.rate < best * SCALING_GAIN:
                return     # 갈래를 늘려도 15% 안 빨라짐 - 여기가 이 장비 · 파일러의 한계 언저리

    def _one_step(self, index: int, step: Step, queues: List[RootQueue], settings, result: TestResult,
                  round_no: int = 1) -> Tuple[Optional[str], Optional[StepResult]]:
        """쉬고(그동안 바로 앞 바탕을 재고) · 걸고 · 남긴다. (멈출 까닭 또는 None, 잰 것 - 걸기 전에
        멈췄으면 None). 둘째 바퀴(`round_no` > 1)면 첫 바퀴 줄과 합쳐 그 자리에 둔다."""

        if self._stop.is_set():
            return END_STOPPED, None
        if self.scan_started or self._scan_running():
            return END_SCAN, None
        quiet = self._rest(index, step, settings)
        if self._stop.is_set():
            return END_STOPPED, None
        jobs = [LaneJob(queues[lane % len(queues)].batch(), step.workers, float(self.step_seconds), lane)
                for lane in range(step.lanes)]
        previous = (next((item for item in result.steps if item.key == step.key), None)
                    if round_no > 1 else None)
        best_rate = best_rate_below([item for item in result.steps if item is not previous],
                                    step.lanes * step.workers)
        measured = self._measure(index, step, jobs, self.step_seconds, settings,
                                 baseline=result.baseline, best_rate=best_rate, quiet=quiet)
        measured.round = round_no
        again = [queues[lane % len(queues)].advance(used) for lane, used in enumerate(self._last_used)]
        if any(again):
            measured.rewalked = True
            measured.problems = problem_letters(measured, settings, result.baseline, best_rate)
        if self.deep:
            result.raw.append(measured)
        if previous is None:
            result.steps.append(measured)
            shown = measured
        elif measured.cut and not measured.braked:
            shown = previous    # 둘째 바퀴가 멈춤 · 시간 넘김으로 끊겼다 - 첫 바퀴 값만 둔다
        else:
            shown = merge_rounds(previous, measured)
            result.steps[result.steps.index(previous)] = shown
        self._emit("step", index=index, step=shown)
        if self.scan_started:
            return END_SCAN, measured
        if self._stop.is_set():
            return END_STOPPED, measured
        return None, measured

    def _rest(self, index: int, step: Step, settings) -> Optional[StepResult]:
        """단계 사이에 쉰다 - 앞 1/3 은 왕복이 가라앉게 그냥, 나머지는 재서 '바로 앞 바탕' 으로."""

        self._emit("phase", index=index, key=step.key, phase="rest", seconds=self._rest_seconds)
        settle = self._rest_seconds / 3.0
        self._wait_for(settle)
        if self._stop.is_set():
            return None
        self._meter.prime()
        samples: List[dict] = []
        deadline = self._clock() + max(0.0, self._rest_seconds - settle)
        while not self._stop.is_set():
            remaining = deadline - self._clock()
            if remaining <= 0.05:
                break
            self._wait(max(0.05, min(self._sample_seconds, remaining)))
            if self._stop.is_set():
                break
            sample = self._meter.sample()
            if sample:
                samples.append(sample)
        return summarize_step(BASE_STEP, samples, [], settings) if samples else None

    def _lane_steps(self, result: TestResult, volumes: int, busy_at: Optional[int]):
        """볼륨 늘리기 단계를 하나씩 - 앞 단계를 잰 뒤에 다음을 정한다."""

        workers = per_lane_workers(result.steps)
        if workers is None:
            return
        single = next((step for step in result.steps if step.key == f"1x{workers}"), None)
        previous = single.rate if single is not None else None
        for lanes in lane_counts(volumes):
            if busy_at is not None and lanes * workers >= busy_at:
                return
            key = f"{lanes}x{workers}"
            done = next((step for step in result.steps if step.key == key), None)
            if done is None:
                yield Step(key, lanes, workers, ("lanes",))
                done = next((step for step in result.steps if step.key == key), None)
            if done is None or done.cut or not done.rate or done.night == "busy":
                return
            if previous and done.rate < previous * SCALING_GAIN:
                return     # 갈래를 늘려도 15% 안 빨라짐 - 더 늘리면 얹기만 한다
            previous = done.rate

    def _wait_for(self, seconds: float) -> None:
        deadline = self._clock() + max(0.0, seconds)
        while not self._stop.is_set():
            remaining = deadline - self._clock()
            if remaining <= 0:
                return
            self._wait(min(1.0, remaining))

    def _measure(self, index: int, step: Step, jobs: Optional[List[LaneJob]], seconds: float, settings,
                 baseline: Optional[StepResult] = None, best_rate: Optional[float] = None,
                 quiet: Optional[StepResult] = None) -> StepResult:
        samples: List[dict] = []
        overloaded_run = 0
        braked = False
        self._last_used: List[int] = []
        self._meter.prime()
        started = self._clock()
        if jobs:
            self._lanes.start(jobs)    # 멈춤을 지우고 건다
            if self._stop.is_set():    # 그 틈에 사람이 멈췄다 - 다시 건다
                self._lanes.stop()
        # 갈래가 지금까지 읽은 것 (`ThreadLanes.seen` · `ProcessLanes.seen`) - 없는 갈래(시험용)는 빼고
        seen = getattr(self._lanes, "seen", None) if jobs else None
        self._emit("phase", index=index, key=step.key, phase="measure", seconds=seconds)
        cut = False
        at_end: Optional[Tuple[int, float]] = None
        while True:
            elapsed = self._clock() - started
            if self._stop.is_set():
                cut = bool(jobs)   # 갈래에는 `request_stop` 이 이미 멈춤을 걸었다
                break
            if jobs:
                if self._lanes.done():
                    break
                if elapsed >= seconds:
                    # 단계 끝 - 지금까지 읽은 것을 판에서 읽고, 갈래를 바로 멈춘다 (큰 폴더를 읽던
                    # 갈래도 그 폴더를 버리고 나온다 - `walker.STOP_ENTRY_MASK`). 판이 없으면 갈래 결과로.
                    at_end = self._read_seen(seen, elapsed)
                    self._lanes.stop()
                    break
            elif elapsed >= seconds:
                break
            pause = self._sample_seconds if jobs else min(self._sample_seconds, seconds - elapsed)
            self._wait(max(0.05, pause))
            if self._stop.is_set():
                continue
            sample = self._meter.sample()
            if sample:
                samples.append(sample)
                if jobs and not braked:
                    overloaded_run = overloaded_run + 1 if overloaded(settings, sample) else 0
                    if overloaded_run >= BRAKE_SAMPLES:
                        # 비상 멈춤 - 남이 잇달아 과부하다. 단계 끝을 기다리지 않는다.
                        braked = cut = True
                        self._lanes.stop()
                        logger.warning("부하 시험 %s 비상 멈춤 - 표본 %d개가 잇달아 과부하", step.key,
                                       overloaded_run)
            progress = None
            if seen is not None:
                try:
                    progress = seen()
                except Exception:  # 판을 못 읽어도 시험은 간다
                    logger.debug("갈래 판 읽기 실패", exc_info=True)
            if sample or progress is not None:
                self._emit("sample", index=index, key=step.key, sample=sample or {}, seen=progress,
                           elapsed=self._clock() - started, seconds=seconds)
            if braked:
                break
            if self._scan_running():
                self.scan_started = True
                cut = True
                if jobs:
                    self._lanes.stop()
                else:
                    break
        lanes = self._lanes.results(LANE_GRACE_SECONDS) if jobs else []
        self._last_used = [lane.roots_used for lane in lanes]
        return summarize_step(step, samples, lanes, settings, baseline=baseline, best_rate=best_rate, cut=cut,
                              quiet=quiet, braked=braked, at_end=at_end)

    @staticmethod
    def _read_seen(seen, elapsed: float) -> Optional[Tuple[int, float]]:
        """단계 끝의 `(항목 수, 초)` - 갈래 판(`seen`)의 파일 + 폴더. 판이 없거나 못 읽으면 None."""

        if seen is None:
            return None
        try:
            files, folders, _kb = seen()
        except Exception:  # 판을 못 읽으면 갈래 결과로 잰다
            logger.debug("단계 끝 갈래 판 읽기 실패", exc_info=True)
            return None
        return int(files) + int(folders), float(elapsed)

    def _finish(self, result: TestResult, end: str, skipped: Sequence[Step]) -> TestResult:
        result.end = end
        result.skipped = [step.key for step in skipped]
        day, night = recommend(result.steps, result.baseline)
        result.day = day.key if day else None
        result.night = night.key if night else None
        result.finished_at = _utc_now()
        if self._save:
            save(self._data_dir, result)
        self._emit("done", result=result)
        return result


# ---------------------------------------------------------------------------
# 피드백 코드 (`SM T…`) 풀기 - `smvwp_cli.py fb` 가 부른다 (`feedback.decode`)
# ---------------------------------------------------------------------------

_HEAD = re.compile(r"(?<![A-Za-z0-9])T\d{4}\.\d+(?![\d.])", re.IGNORECASE)
_STEP = re.compile(r"(\d+)[xX×](\d+)((?:-[^-\s]*)*)")
LEVEL_NAMES = {"o": "여유", "w": "주의", "b": "과부하"}
_FLAGS = re.compile(r"[owbOWB]{2}[A-Za-z]*")
_A = re.compile(r"\d+-\d+-\d+-[A-Za-z]\d(?:-[Gg]\d+)?(?:-[Tt][1-7]\d\d)?")
_KEY = r"(?:\d+[xX×]\d+|[xX])"
_S = re.compile(rf"({_KEY})-({_KEY})-({_KEY})-([\dxX.]+)-([\dxX.]+)-([\dxX.]+)")


def is_code(text: str) -> bool:
    return bool(_HEAD.search(text))


def _value(text: str, unit: str = "", unknown: str = "모름") -> str:
    return unknown if text.lower() in ("x", "") else f"{text}{unit}"


def _machine_share(ours: str, cpus: Optional[int]) -> str:
    """`190` (코어 하나 = 100) 을 논리 CPU 수로 나눠 ` (서버 논리 CPU 80개의 2.4%)`."""

    try:
        value = float(ours)
    except ValueError:
        return ""
    if not cpus:
        return ""
    share = value / cpus
    return f" (= {value / 100:.1f}코어, 서버 논리 CPU {cpus}개의 {share:.1f}%)"


def cpus_in(text: str) -> Optional[int]:
    """글 어디든 `H…` 의 논리 CPU, 없으면 `A…` 의 코어 - 단계 줄을 따로 풀 때도 쓰게."""

    from . import server_spec

    found = None
    for token in re.split(r"[\s\[\]▶◀]+", text or ""):
        upper = token.upper()
        if upper.startswith("H"):
            threads = server_spec.threads_in(token[1:])
            if threads:
                return threads
        elif upper.startswith("A") and _A.fullmatch(token[1:]):
            found = found or int(token[1:].split("-")[0]) or None
    return found


def _describe_step(text: str, cpus: Optional[int] = None) -> List[str]:
    match = _STEP.fullmatch(text)
    if not match:
        return [f"  {text}: ?"]
    lanes, workers = match.group(1), match.group(2)
    parts = match.group(3).split("-")[1:]
    flags = parts.pop() if parts and _FLAGS.fullmatch(parts[-1]) else ""
    parts += [""] * (9 - len(parts))
    rate, ours, rank, share, rtt, blocked, queue, load, ref = parts[:9]
    line = (f"{lanes}갈래 x {workers}스레드 - 초당 {_value(rate, '천 항목')} · 우리 CPU {_value(ours, '%')}"
            f"{_machine_share(ours, cpus)}"
            f" · top {_value(rank, '위')} · 쓰이는 CPU 중 {_value(share, '%')}"
            f" · NFS 왕복 {_value(rtt, 'ms')} · 남 대기 {_value(blocked)}")
    extra = []
    if queue:
        extra.append(f"이 장비 안 NFS 줄 {_value(queue, 'ms')}")
    if load:
        extra.append(f"load {_value(load)}" + (f" (논리 CPU {cpus}개)" if cpus else ""))
    if ref:
        extra.append(f"견준 바탕 왕복 {_value(ref, 'ms')}")
    if extra:
        line += " · " + " · ".join(extra)
    out = [line]
    flags = flags.lower()
    if len(flags) >= 2 and flags[0] in LEVEL_NAMES and flags[1] in LEVEL_NAMES:
        out.append(f"    판정: 낮 {LEVEL_NAMES[flags[0]]} · 밤 {LEVEL_NAMES[flags[1]]}")
        for letter in flags[2:]:
            out.append(f"    문제 {letter}: {PROBLEM_NAMES.get(letter, '?')}")
    return out


def decode_code(text: str, cpus: Optional[int] = None) -> List[str]:
    """`SM T…` 줄을 칸마다 풀어 말한다. `cpus` - 다른 줄에서 찾은 논리 CPU 수 (`cpus_in`)."""

    from . import server_spec

    cpus = cpus_in(text) or cpus
    out: List[str] = []
    for token in re.split(r"[\s\[\]▶◀]+", text):
        if not token or token.upper() == "SM":
            continue
        upper = token.upper()
        if _HEAD.fullmatch(token):
            out.append(f"{token}: 부하 시험 코드 - 판 20xx.{upper[1:3]}.{upper[3:5]}.{upper.split('.', 1)[1]}")
            continue
        letter, rest = upper[0], token[1:]
        if letter == "A" and _A.fullmatch(rest):
            cores, volumes, seconds, how = rest.split("-")[:4]
            more = {part[0].lower(): part[1:] for part in rest.split("-")[4:]}
            engine = "du" if how[0].lower() == "d" else "python"
            text = (f"A 이 장비: 코어 {cores} · 볼륨 {volumes} · 단계마다 {seconds}초 · 엔진 {engine}"
                    f" · {'볼륨마다 프로세스' if how[1] == '1' else '한 프로세스'}")
            if "g" in more:
                text += f" · 깊은 시험 ({more['g']}번씩 재서 합침, 한계 찾기)"
            if "t" in more:
                day, hour = int(more["t"][0]), int(more["t"][1:])
                shift = "낮" if 6 <= hour < 22 else "밤"
                text += f" · {WEEKDAYS[day - 1]}요일 {hour}시에 걸음 ({shift}{' · 주말' if day >= 6 else ''})"
            out.append(text)
            continue
        if letter == "B" and re.fullmatch(r"[\dx.]+(-[\dx.]+){0,5}", rest, re.IGNORECASE):
            values = rest.split("-") + [""] * 6
            text = (f"B 바탕 (안 걸었을 때): 남 CPU {_value(values[0], '%')} · NFS 왕복 "
                    f"{_value(values[1], 'ms')} · 남 대기 {_value(values[2])} · 우리(창) {_value(values[3], '%')}")
            if values[4]:
                text += f" · 이 장비 안 NFS 줄 {_value(values[4], 'ms')}"
            if values[5]:
                text += f" · load {_value(values[5])}"
            out.append(text)
            continue
        if letter in ("D", "N") and (rest == "0" or _STEP.fullmatch(rest)):
            name = "낮 베스트" if letter == "D" else "밤 · 주말 베스트"
            if rest == "0":
                out.append(f"{letter} {name}: 없음 - 걸어 본 세기 가운데 맞는 것이 없음")
            else:
                described = _describe_step(rest, cpus)
                out.append(f"{letter} {name}: {described[0]}")
                out += described[1:]
            continue
        if letter == "S" and _S.fullmatch(rest):
            keys_and_gains = _S.fullmatch(rest).groups()
            parts = []
            for period, key, gain in zip(PERIODS, keys_and_gains[:3], keys_and_gains[3:]):
                now = "모름" if key.lower() == "x" else key
                told = "" if gain.lower() == "x" else f" (베스트 속도는 이것의 {gain}배)"
                parts.append(f"{PERIOD_NAMES[period]} {now}{told}")
            out.append("S 지금 설정: " + " · ".join(parts))
            out.append("    주말 · 공휴일 베스트는 밤 베스트와 같은 세기 (남에게 주는 영향만 보는 같은 기준)")
            continue
        if letter == "R" and re.fullmatch(r"[A-Za-z]-\d+-\d+", rest):
            end, done, planned = rest.split("-")
            out.append(f"R 끝: {END_NAMES.get(end.lower(), end + ' ?')} ({done}/{planned} 단계)")
            continue
        if letter in ("H", "F"):
            described = server_spec.decode_field(letter, rest)
            if described:
                out += described
                continue
        if _STEP.fullmatch(token):
            out += _describe_step(token, cpus)
            continue
        out.append(f"  {token}: ?")
    return out


# ---------------------------------------------------------------------------
# 터미널에 찍는 말 (`smvwp_cli.py loadtest`)
# ---------------------------------------------------------------------------

def step_name(names: Sequence[str]) -> str:
    return " · ".join(STEP_NAMES.get(name, name) for name in names)


def sample_text(sample: dict) -> str:
    parts = []
    if sample.get("ours") is not None:
        parts.append(f"우리 CPU {sample['ours']:.0f}%")
    if sample.get("rank"):
        parts.append(f"top {sample['rank']}위")
    if sample.get("share") is not None:
        parts.append(f"쓰이는 CPU 중 {sample['share']:.0f}%")
    if sample.get("others") is not None:
        parts.append(f"남 CPU {sample['others']:.0f}%")
    if sample.get("rtt") is not None:
        parts.append(f"NFS 왕복 {sample['rtt']:.1f}ms")
    if sample.get("queue") is not None:
        parts.append(f"줄 {sample['queue']:.2f}ms")
    parts.append(f"남 대기 {sample.get('blocked_others') or 0}")
    if sample.get("load1") is not None:
        parts.append(f"load {sample['load1']:.1f}")
    return " · ".join(parts)


def seen_text(seen, elapsed: float) -> str:
    """갈래가 이 단계에서 지금까지 읽은 것 - `파일 12,345 · 폴더 1,234 · 340.0 GB · 초당 1,140`."""

    from . import formatting

    files, dirs, kb = seen
    parts = [f"파일 {int(files):,}", f"폴더 {int(dirs):,}", formatting.format_kb(int(kb))]
    if elapsed > 0:
        parts.append(f"초당 {(files + dirs) / elapsed:,.0f}")
    return " · ".join(parts)


SETTING_NAMES = {"daytime_parallel_volumes": "낮 동시 볼륨", "daytime_walk_workers": "낮 계정 안 스레드",
                 "nightly_parallel_accounts": "평일 밤 동시 볼륨",
                 "weekend_parallel_accounts": "주말 동시 볼륨", "checkpoint_workers": "계정 안 동시 작업"}


def best_text(best: Best, cpus: Optional[int] = None) -> str:
    """터미널 한 줄 - `낮: 1x8 - 낮 동시 볼륨 1 · 낮 계정 안 스레드 8 · 초당 6.4천 항목 · 지금 1x2 의 3.6배 …`"""

    name = PERIOD_NAMES.get(best.period, best.period)
    now = best.current_key or "?"
    if best.step is None:
        return f"{name}: 없음 - 걸어 본 세기 가운데 맞는 것이 없음 (지금 {now})"
    step = best.step
    parts = [" · ".join(f"{SETTING_NAMES.get(key, key)} {value}" for key, value in best.values().items())]
    parts.append(f"초당 {_rate(step.rate)}천 항목")
    if best.same:
        parts.append("지금 설정 그대로")
    elif best.gain is not None:
        busy = " (지금 것은 과부하)" if best.current is not None and best.current.night == "busy" else ""
        parts.append(f"지금 {now} 의 {best.gain:.1f}배{busy}")
    elif best.current_skipped:
        parts.append(f"지금 {now} 은 과부하 뒤라 걸지 않음")
    if step.ours is not None:
        ours = f"우리 CPU {step.ours:.0f}%"
        if cpus:
            ours += f" (서버 논리 CPU {cpus}개의 {step.ours / cpus:.1f}%)"
        parts.append(ours)
    if step.rounds > 1:
        parts.append(f"{step.rounds}번 재서 합침")
    if step.rtt is not None:
        parts.append(f"NFS 왕복 {step.rtt:.1f}ms")
    rule = " (밤과 같은 기준)" if best.period == "weekend" else ""
    return f"{name}: {step.label}{rule} - " + " · ".join(parts)


def result_cpus(result) -> Optional[int]:
    server = result.server() if result is not None else None
    return (server.threads if server is not None else None) or (result.cores if result is not None else None)


def step_text(step: StepResult) -> str:
    level = {"ok": "여유", "watch": "주의", "busy": "과부하"}
    parts = []
    if step.lanes:
        parts.append(f"초당 {_rate(step.rate)}천 항목")
    if step.ours is not None:
        parts.append(f"우리 CPU {step.ours:.0f}% (최고 {step.ours_peak or 0:.0f}%)")
    if step.rank:
        parts.append(f"top {step.rank}위")
    if step.share is not None:
        parts.append(f"쓰이는 CPU 중 {step.share:.0f}%")
    if step.others is not None:
        parts.append(f"남 CPU {step.others:.0f}%")
    if step.rtt is not None:
        parts.append(f"NFS 왕복 {step.rtt:.1f}ms (최고 {step.rtt_peak or 0:.1f})")
    if step.queue is not None:
        parts.append(f"이 장비 안 NFS 줄 {step.queue:.2f}ms")
    if step.ref_rtt is not None:
        parts.append(f"견준 바탕 왕복 {step.ref_rtt:.1f}ms ({'바로 앞 쉼' if step.ref == 'quiet' else '첫 바탕'})")
    if step.blocked is not None:
        parts.append(f"남 대기 {step.blocked:.1f}")
    if step.load is not None:
        parts.append(f"load {step.load:.0f}")
    if step.rounds > 1:
        parts.append(f"{step.rounds}번 잼 (" + " / ".join(f"{_rate(rate)}천" for rate in step.rates) + ")")
    parts.append(f"낮 {level.get(step.day, step.day)} · 밤 {level.get(step.night, step.night)}")
    text = " · ".join(parts)
    if step.problems:
        text += " | " + ", ".join(PROBLEM_NAMES.get(letter, letter) for letter in step.problems)
    return text
