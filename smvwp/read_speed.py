"""계정 하나가 파일을 분당 몇 개씩 읽었나, 어느 세기였고 그 세기에서 기대한 만큼인가 (Qt 없음).

2026-12-31 사용자 "그럼 결과 쪽에서 보여 줄 때도 파일이 몇 개고 분당 몇 개의 파일을 현재 어느 세기로 그 정도 속도가
나오는지, 기대되는 속도로 읽었는지도 볼 수 있겠네". 바로 앞의 물음은 "1시간에 10테라가 넘게도 측정하고 수백 기가만 하고
끝나기도 하는데 단순 파일 개수인가" 였다. 스캔은 이름 · 크기 · 날짜만 물으므로 걸리는 시간은 용량이 아니라 파일 수로
정해지는데, 화면은 용량과 폴더 수만 보였다.

## 기대한 빠르기

부하 시험(`loadtest`)이 같은 장비에서 세기마다 초당 몇 항목(파일 + 폴더)을 걷는지 재 두었다. 갈래 하나가 계정 하나라
`시험의 빠르기 / 갈래 수` 가 계정 하나의 몫이다 (`Curve`). 그런데 설정이 7x16 이어도 그때의 세기는 다를 수 있다.

- 안전장치가 낮췄으면 그 세기로 견준다 (`loadguard.levels`).
- 함께 돈 계정이 셋뿐이면 갈래가 일곱이어도 3x16 이다 - 하나의 몫은 더 크다.
- 허용 갈래보다 도는 계정이 많으면 먼저 시작한 계정부터 읽고 나머지는 선다 (`loadwatch.VolumeGate`). 선 동안은 읽는
  시간이 아니다 - 빼지 않으면 세워 둔 계정이 '느린 계정' 으로 보인다.

그래서 계정이 돈 동안을 세기가 같은 조각으로 나눠, 조각마다의 기대를 시간으로 더한다 (`_stays`).

## 백업 계정 - 센 파일과 읽은 파일

백업 계정은 폴더마다 바뀌었나만 묻고, 바뀌지 않은 폴더의 파일은 다시 읽지 않고 기억에서 꺼내 센다 (`dir_memo`).
2026-12-31 첫 판은 그 파일까지 시간으로 나눠, 바뀐 폴더에서 수십만 개를 읽은 백업이 '분당 1,260만개' 였다 (사용자
"백업 계정은 바뀐 폴더만 잰 건데 분당 파일 기대 대비는 이게 맞나 싶음, 지나치게 높음"). 이제 빠르기는 **정말로 읽은
파일**(`Speed.read`)로만 낸다. 그래도 들인 시간은 거의 다 폴더를 묻는 데 갔으므로, 백업의 빠르기는 '분당 폴더' 로 말하고
부하 시험과 견주지 않는다 (`KEPT`). 몇 개를 꺼냈는지 남기지 않은 옛 판의 기록이면 모른다고 한다.

## 견주지 않는 때 (`Speed.note`)

바뀐 폴더만 읽은 백업 말고도, 부하 시험을 한 적이 없거나, 읽은 시간이 1분도 안 되거나, 세기가 기록에 없으면 빠르기만
말한다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import i18n, loadguard
from .formatting import format_count, length_text, to_local

# 판정의 금 - 읽은 빠르기 / 기대한 빠르기.
#
# 스캔은 부하 시험과 같은 것을 묻지만 이름 목록 · 검증 이름 규칙 · 주인별 합계를 더 한다. 2026-12-31 에 재 보니 파일마다
# 6.6µs 를 더 써서, 실기의 빠르기로 옮기면 시험의 86 ~ 90% 가 제 빠르기다. 시험은 같은 폴더를 거듭 걸어 조금 빠르게
# 나오기도 한다 (`StepResult.rewalked`). 그래서 70% 까지는 기대만큼이다.
ENOUGH = 0.7
BARELY = 0.4
AHEAD = 1.15
# 이 계정의 다른 실행들과 이만큼 안에서 같으면 '늘 이쯤' 이다 (그만큼 볼 실행 수).
LIKE_USUAL = 0.25
USUAL_RUNS = 2
# 이보다 짧게 읽었으면 견주지 않는다 (초).
LEAST_SECONDS = 60.0
# 파일의 이만큼을 기억에서 꺼냈으면 견줄 빠르기가 아니다 - 들인 시간이 파일이 아니라 폴더를 묻는 데 갔다.
KEPT_SHARE = 0.2
# 폴더 하나에 파일이 평균 이만큼이면 스레드를 늘려도 빨라지지 않는다 - 폴더 하나는 한 스레드가 읽는다.
FLAT_FILES = 5_000
# 이 안에 함께 시작한 계정은 내준 차례대로 선다 (갈래 프로세스가 뜨는 데 몇 초씩 다르게 걸린다).
TOGETHER = timedelta(seconds=30)

# 판정 (`Speed.verdict`) - 화면 글 `rate.verdict.<이름>`
FAST = "fast"
GOOD = "good"
SLOW = "slow"
CRAWL = "crawl"
USUAL = "usual"          # 느리지만 이 계정은 늘 이쯤이다
# 견주지 않은 까닭 (`Speed.note`) - 화면에서는 판정 자리에
KEPT = "kept"
SHORT = "short"
NO_TEST = "no_test"
NO_LEVEL = "no_level"


@dataclass
class Speed:
    """계정 하나가 한 실행에서 얼마나 빨리 읽었나."""

    files: Optional[int] = None        # 센 파일 (기억에서 꺼낸 것까지 - 정말로 읽은 것은 `read`)
    folders: Optional[int] = None      # 들른 폴더 - 결과 줄에서 센 것(`rough`)이면 모른다
    kept: Optional[int] = None         # 센 파일 가운데 바뀌지 않은 폴더라 기억에서 꺼낸 것
    measured: Optional[int] = None     # 센 파일 가운데 결과가 된 것 - 15분에 끊긴 폴더는 못 끝낸 곳을 다시 읽는다
    seconds: float = 0.0               # 읽는 데 든 시간 (안전장치로 선 동안은 뺀 것)
    held: float = 0.0                  # 안전장치로 선 시간
    level: str = ""                    # 그동안의 세기 - 가장 오래 간 것 ("7x16")
    level_share: float = 0.0           # 읽은 시간 가운데 그 세기의 몫
    top: str = ""                      # 실행이 처음 건 세기
    strengths: Dict[str, float] = field(default_factory=dict)   # 함께 돈 계정까지 친 세기 -> 초 ("3x16")
    together: float = 0.0              # 함께 읽은 계정 수 (평균)
    expected: Optional[float] = None   # 그 세기에서 계정 하나에 기대한 초당 항목
    ratio: Optional[float] = None      # 읽은 빠르기 / 기대한 빠르기
    usual: Optional[float] = None      # 이 계정의 다른 실행들의 `ratio` (가운데 값)
    so_far: bool = False               # 끝을 적기 전 - 끝낸 폴더까지만 셌다
    rough: bool = False                # 순회가 센 수가 아니라 결과 줄에서 센 것
    tested: str = ""                   # 견준 부하 시험의 때와 장비
    test_host: str = ""
    note: str = ""                     # 견주지 않은 까닭

    @property
    def known(self) -> bool:
        """무엇을 얼마 동안 했는지 아나 - 백업이면 몇 개를 정말로 읽었는지는 몰라도 (`read`)."""

        return bool(self.files) and self.seconds > 0

    @property
    def count(self) -> Optional[int]:
        """잰 파일 (다시 읽은 몫은 두 번 세지 않는다)."""

        return self.files if self.measured is None else self.measured

    @property
    def read(self) -> Optional[int]:
        """정말로 읽은 파일. 바뀐 폴더만 읽은 백업인데 몇 개를 꺼냈는지 남기지 않은 기록이면 None."""

        if self.files is None or (self.kept is None and self.note == KEPT):
            return None
        return self.files - (self.kept or 0)

    @property
    def per_minute(self) -> Optional[float]:
        """분당 읽은 파일 - 15분에 끊겨 다시 읽은 것도 읽은 것이다."""

        return self.read * 60 / self.seconds if self.known and self.read is not None else None

    @property
    def folders_per_minute(self) -> Optional[float]:
        """분당 폴더 - 바뀐 폴더만 읽는 백업의 빠르기."""

        return self.folders * 60 / self.seconds if self.known and self.folders is not None else None

    @property
    def expected_per_minute(self) -> Optional[float]:
        """기대한 분당 파일 - 화면의 %와 맞게 읽은 빠르기에서 거꾸로 (견준 것은 파일 + 폴더다)."""

        rate = self.per_minute
        return rate / self.ratio if rate and self.ratio else None

    @property
    def lowered(self) -> bool:
        """안전장치가 낮춘 세기로 읽은 시간이 더 길었나."""

        return bool(self.level and self.top) and loadguard.weight(self.level) < loadguard.weight(self.top)

    @property
    def flat(self) -> bool:
        """폴더 하나하나에 파일이 아주 많아 여러 스레드로 나눠 읽지 못했나."""

        return bool(self.files and self.folders) and self.files / self.folders >= FLAT_FILES

    @property
    def verdict(self) -> str:
        if self.note:
            return self.note
        if self.ratio is None:
            return ""
        if self.ratio >= AHEAD:
            return FAST
        if self.ratio >= ENOUGH:
            return GOOD
        if self.usual and abs(self.ratio / self.usual - 1) <= LIKE_USUAL:
            return USUAL
        return SLOW if self.ratio >= BARELY else CRAWL


@dataclass
class Found:
    """스캔 DB 의 결과 줄에서 센 것 - 그 실행에서 끝낸 폴더들의 파일 수와 마지막으로 끝낸 때 (현지)."""

    files: int
    last: datetime


# ---------------------------------------------------------------------------
# 부하 시험 -> 계정 하나의 빠르기
# ---------------------------------------------------------------------------

@dataclass
class Curve:
    """세기마다 계정 하나의 초당 항목 - 부하 시험 하나에서."""

    points: Dict[int, List[Tuple[int, float]]]   # 스레드 -> [(갈래, 갈래 하나의 초당 항목)] 갈래 차례로
    files_share: float = 1.0                      # 항목 가운데 파일 (폴더 수를 모르는 줄은 파일끼리 견준다)
    tested: str = ""
    host: str = ""

    @classmethod
    def of(cls, result) -> Optional["Curve"]:
        """끝까지 잰 단계만 - 끊겼거나 비상 멈춤이 걸린 단계의 빠르기는 그 세기의 것이 아니다."""

        points: Dict[int, List[Tuple[int, float]]] = {}
        files = items = 0
        for step in (result.steps if result is not None else ()):
            if not step.lanes or not step.workers or not step.rate or step.cut or step.braked or step.error:
                continue
            points.setdefault(int(step.workers), []).append((int(step.lanes), step.rate / step.lanes))
            if step.files and step.items:
                files, items = files + step.files, items + step.items
        if not points:
            return None
        for known in points.values():
            known.sort()
        return cls(points, files / items if items else 1.0, result.started_at, result.host)

    def per_account(self, lanes: int, threads: int) -> float:
        """시험하지 않은 세기는 그 사이의 값으로 - 갈래는 곧게, 스레드는 갑절마다 같은 비로 (왕복을 기다리는 일이라
        스레드 수에 거의 비례한다)."""

        tested = sorted(self.points)
        below = max((known for known in tested if known <= threads), default=None)
        above = min((known for known in tested if known >= threads), default=None)
        if below is None:
            return self._at(above, lanes) * threads / above
        if above is None or above == below:
            return self._at(below, lanes)
        way = math.log(threads / below) / math.log(above / below)
        low, high = self._at(below, lanes), self._at(above, lanes)
        return low * (high / low) ** way

    def _at(self, threads: int, lanes: int) -> float:
        known = self.points[threads]
        for (fewer, slow), (more, fast) in zip(known, known[1:]):
            if fewer <= lanes <= more:
                return slow + (fast - slow) * (lanes - fewer) / (more - fewer)
        return known[0][1] if lanes < known[0][0] else known[-1][1]


def curve_for(results: Iterable, host: str) -> Optional[Curve]:
    """그 실행이 돈 장비의 시험, 없으면 (어느 장비였는지 모르면) 가장 새것."""

    curves = sorted((curve for curve in map(Curve.of, results) if curve is not None),
                    key=lambda curve: curve.tested, reverse=True)
    return next((curve for curve in curves if host and curve.host == host), curves[0] if curves else None)


# ---------------------------------------------------------------------------
# 계정이 돈 동안의 세기
# ---------------------------------------------------------------------------

@dataclass
class _Stay:
    """계정 하나가 도는 동안 - 세기마다 읽은 시간과 선 시간."""

    strengths: Dict[str, float] = field(default_factory=dict)   # 실제로 함께 읽은 계정 수로
    allowed: Dict[str, float] = field(default_factory=dict)     # 안전장치가 허용한 세기로
    crowd: float = 0.0                                          # 함께 읽은 계정 수 x 초
    held: float = 0.0


def _in_turn(blocks: Sequence) -> List:
    """먼저 시작한 차례로 - 거의 함께 시작한 것끼리는 내준 차례로."""

    out: List = []
    near: List = []
    for block in sorted(blocks, key=lambda block: block.started):
        if near and block.started - near[-1].started > TOGETHER:
            out += sorted(near, key=lambda block: block.position)
            near = []
        near.append(block)
    return out + sorted(near, key=lambda block: block.position)


def _stays(blocks: Sequence, pieces, until: Dict[str, datetime], horizon: datetime) -> Dict[str, _Stay]:
    """계정마다 `until` 까지의 `_Stay`. `pieces` 는 `loadguard.levels` 의 것."""

    line = _in_turn(blocks)
    spans = [(block.started, block.ended or horizon) for block in line]
    marks = sorted({moment for span in spans for moment in span} | set(until.values()))
    stays = {block.account_id: _Stay() for block in line}
    for since, to, level in pieces:
        since, to = _naive(since), _naive(to)
        edges = [since, *(mark for mark in marks if since < mark < to), to]
        strength = loadguard.parse_label(level)
        if strength is None and level != loadguard.HELD:
            continue                         # 세기를 적지 않던 때의 실행
        for start, end in zip(edges, edges[1:]):
            running = [block for block, (begun, ended) in zip(line, spans) if begun <= start and ended >= end]
            reading = min(len(running), strength[0]) if strength is not None else 0
            seconds = (end - start).total_seconds()
            for turn, block in enumerate(running):
                if end > until[block.account_id]:
                    continue
                stay = stays[block.account_id]
                if turn >= reading:
                    stay.held += seconds
                    continue
                actual = loadguard.label((reading, strength[1]))
                stay.strengths[actual] = stay.strengths.get(actual, 0.0) + seconds
                stay.allowed[level] = stay.allowed.get(level, 0.0) + seconds
                stay.crowd += reading * seconds
    return stays


def _naive(moment: datetime) -> datetime:
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment


# ---------------------------------------------------------------------------
# 이야기에 붙이기
# ---------------------------------------------------------------------------

def add(story, events: Sequence[dict], tests: Iterable, top: str = "",
        found: Optional[Dict[str, Found]] = None) -> None:
    """실행 하나의 계정마다 `Block.speed` 를 붙인다 (`night_story.Story`).

    `events` 는 안전장치 기록, `tests` 는 부하 시험 결과들 (`loadtest.load_all`), `top` 은 실행이 처음 건 세기 (기록에
    있으면 그것이 먼저), `found` 는 끝 줄에 파일 수가 없는 계정의 것."""

    begun = [block for block in story.blocks if block.started is not None]
    if not begun or story.started is None:
        return
    found = found or {}
    horizon = story.ended or story.now or datetime.now()
    top, pieces = loadguard.levels(events, story.run_id, story.started.astimezone(), horizon.astimezone(), top)
    host = next((str(event.get("host") or "") for event in events
                 if str(event.get("run_id") or "") == story.run_id), "")
    curve = curve_for(tests, host)
    until = {}
    for block in begun:
        seen = found.get(block.account_id)
        until[block.account_id] = block.ended or (seen.last if seen is not None else horizon)
    stays = _stays(begun, pieces, until, horizon)
    for block in begun:
        block.speed = _speed(block, stays[block.account_id], curve, top, found.get(block.account_id),
                             until[block.account_id])


def _speed(block, stay: _Stay, curve: Optional[Curve], top: str, seen: Optional[Found], until: datetime) -> Speed:
    working = sum(stay.strengths.values())
    level = max(stay.allowed, key=lambda name: stay.allowed[name], default=top)
    speed = Speed(level=level, level_share=stay.allowed.get(level, 0.0) / working if working else 0.0, top=top,
                  strengths=stay.strengths, together=stay.crowd / working if working else 0.0,
                  held=stay.held if block.held_seconds is None else block.held_seconds)
    speed.so_far = block.ended is None
    span = (until - block.started).total_seconds()
    if block.walk_seconds is None:          # 끝 줄이 없다 (끊김 · 옛 판의 도는 스캔) - 끝낸 폴더들까지의 시간
        speed.seconds = max(0.0, span - stay.held) if seen is not None else 0.0
    elif block.held_seconds is None:        # 판 .30.2 까지 - 걸은 시간에 걷다가 선 동안이 들어 있다
        between = max(0.0, span - block.walk_seconds - float(block.save_seconds or 0))
        speed.seconds = max(0.0, block.walk_seconds - max(0.0, stay.held - between))
    else:
        speed.seconds = block.walk_seconds
    if block.files is not None:
        speed.files, speed.kept, speed.measured = block.files, block.kept_files, block.measured_files
        speed.folders = int(block.items or 0) - block.files
    elif seen is not None:
        speed.files, speed.rough = seen.files, True
    if not speed.known:
        return speed
    speed.note = _why_not(block, speed, curve)
    if speed.note:
        return speed
    spent = sum(stay.strengths.values())
    speed.expected = sum(curve.per_account(*loadguard.parse_label(name)) * seconds
                         for name, seconds in stay.strengths.items()) / spent
    speed.tested, speed.test_host = curve.tested, curve.host
    if speed.folders is not None:
        speed.ratio = (speed.read + speed.folders) / speed.seconds / speed.expected
    else:
        speed.ratio = speed.read / speed.seconds / (speed.expected * curve.files_share)
    return speed


def _why_not(block, speed: Speed, curve: Optional[Curve]) -> str:
    """부하 시험과 견주지 않을 까닭 (견주면 빈 글)."""

    if (speed.kept or 0) >= speed.files * KEPT_SHARE or (block.backup and speed.kept is None):
        return KEPT
    if speed.seconds < LEAST_SECONDS:
        return SHORT
    if not speed.strengths:
        return NO_LEVEL
    return "" if curve is not None else NO_TEST


def compare(stories: Iterable, among: Optional[Iterable] = None) -> None:
    """계정마다 다른 실행들에서는 기대의 몇 %였나 (`Speed.usual`). `among` 은 견줄 실행들 (없으면 `stories` 끼리)."""

    stories = [story for story in stories if story is not None]
    known: Dict[str, Dict[str, float]] = {}
    for story in (stories if among is None else among):
        for block in story.blocks:
            if block.speed is not None and block.speed.ratio is not None:
                known.setdefault(block.account_id, {})[story.run_id] = block.speed.ratio
    for story in stories:
        for block in story.blocks:
            if block.speed is None:
                continue
            others = [ratio for run_id, ratio in known.get(block.account_id, {}).items() if run_id != story.run_id]
            block.speed.usual = median(others) if len(others) >= USUAL_RUNS else None


def joined(speeds: Iterable[Optional[Speed]]) -> Optional[Speed]:
    """한 밤에 여러 번 나눠 잰 계정 하나 (`run_history.Row`) - 파일과 시간은 더하고, 기대는 시간으로 고른다.

    하나라도 견줄 수 없으면 견줄 수 있는 것끼리만 견준다 - 합쳐서 바뀐 폴더만 읽은 백업이면 견주지 않는다. 계정끼리 더하는
    것이 아니다."""

    known = [speed for speed in speeds if speed is not None and speed.known]
    if len(known) < 2:
        return known[0] if known else None
    out = Speed(so_far=any(speed.so_far for speed in known), rough=any(speed.rough for speed in known))
    for name in ("files", "folders", "kept", "measured"):
        values = [speed.count if name == "measured" else getattr(speed, name) for speed in known]
        setattr(out, name, None if None in values else sum(values))
    out.seconds, out.held = sum(speed.seconds for speed in known), sum(speed.held for speed in known)
    longest = max(known, key=lambda speed: speed.seconds)
    for name in ("level", "level_share", "top", "tested", "test_host", "usual"):
        setattr(out, name, getattr(longest, name))
    for speed in known:
        for name, seconds in speed.strengths.items():
            out.strengths[name] = out.strengths.get(name, 0.0) + seconds
    out.together = sum(speed.together * speed.seconds for speed in known) / out.seconds
    reads = [speed.read for speed in known]
    judged = [speed for speed in known if speed.ratio is not None]
    if None in reads:
        out.kept, out.note = None, KEPT
    elif out.files - sum(reads) >= out.files * KEPT_SHARE:
        out.kept, out.note = out.files - sum(reads), KEPT
    elif judged:
        # 기대한 양 = 읽은 양 / 비 - 더한 양끼리 견준다
        wanted = sum(speed.read / speed.ratio for speed in judged)
        out.ratio = sum(speed.read for speed in judged) / wanted if wanted else None
    else:
        out.note = longest.note
    return out


# ---------------------------------------------------------------------------
# 화면 글 (`rate.*`) - 지난밤 표 · 요약 · 최근 7일 · 도는 스캔 · 오류 보고가 같은 말을 쓴다
# ---------------------------------------------------------------------------

VERDICT_CHIPS = {FAST: "tier_normal", GOOD: "tier_normal", SLOW: "tier_warn", CRAWL: "tier_alert", USUAL: "soft",
                 KEPT: "soft", NO_TEST: "soft", SHORT: "soft", NO_LEVEL: "soft"}


def _read_count(speed: Speed) -> Optional[int]:
    """읽은 파일 - 15분에 끊겨 다시 읽은 몫은 두 번 세지 않는다. 모르면 None (`Speed.read`)."""

    return None if speed.read is None else min(speed.read, speed.count)


def files_text(speed: Optional[Speed]) -> str:
    """읽은 파일 `6,000만`. 백업이 몇 개를 읽었는지 모르면 센 파일 (곁에 `whole_text`), 그것도 모르면 '-'."""

    if speed is None:
        return "-"
    count = _read_count(speed)
    return format_count(speed.count if count is None else count)


def whole_text(speed: Optional[Speed]) -> str:
    """읽은 파일 곁에 붙는 `전체 1.9억` - 바뀐 폴더만 읽은 백업만. 몇 개를 읽었는지 모르면 그렇다고. 다 읽었으면 빈 글."""

    if speed is None or speed.count is None:
        return ""
    if speed.read is None:
        return i18n.t("rate.whole_unknown")
    return i18n.t("rate.whole", count=format_count(speed.count)) if speed.kept else ""


def files_line(speed: Optional[Speed]) -> str:
    """`파일 6,000만개` · 백업이면 `파일 1.9억개 가운데 164만개 읽음`. 모르면 빈 글."""

    if speed is None or speed.count is None:
        return ""
    if speed.kept and speed.read is not None:
        return i18n.t("rate.files_read" if speed.read else "rate.files_same", whole=format_count(speed.count),
                      count=files_text(speed))
    return i18n.t("rate.files", count=format_count(speed.count))


def files_tip(speed: Speed) -> str:
    """파일 칸의 툴팁 - 줄이지 않은 수."""

    count = _read_count(speed)
    if count is None:
        return i18n.t("rate.exact_unknown", whole=f"{speed.count:,}")
    if speed.kept:
        return i18n.t("rate.exact_read", count=f"{count:,}", whole=f"{speed.count:,}")
    return i18n.t("rate.exact", count=f"{count:,}")


def rate_text(speed: Optional[Speed]) -> str:
    """`분당 110만개`. 바뀐 폴더만 읽은 백업은 `분당 폴더 28만개` - 들인 시간이 거의 다 폴더를 묻는 데 갔다. 모르면 '-'."""

    if speed is None:
        return "-"
    rate, key = ((speed.folders_per_minute, "rate.folders_per_minute") if speed.note == KEPT
                 else (speed.per_minute, "rate.per_minute"))
    return "-" if rate is None else i18n.t(key, count=format_count(rate))


def brief(speed: Optional[Speed]) -> str:
    """도는 스캔의 한 줄 `파일 2,400만개 · 분당 105만개` - 아는 것만."""

    return " · ".join(part for part in (files_line(speed), rate_text(speed)) if part not in ("", "-"))


def percent(ratio: float) -> int:
    return int(round(100 * ratio))


def verdict_chip(speed: Optional[Speed]) -> Optional[Tuple[str, str]]:
    """`(기대만큼 93%, 알약 종류)`. 견주지 않았으면 그 까닭을 짧게, 빠르기조차 모르면 None (`tip`)."""

    verdict = speed.verdict if speed is not None else ""
    if verdict not in VERDICT_CHIPS:
        return None
    share = percent(speed.ratio) if speed.ratio is not None else ""
    return i18n.t(f"rate.verdict.{verdict}", percent=share), VERDICT_CHIPS[verdict]


def percent_chip(speed: Optional[Speed]) -> Optional[Tuple[str, str]]:
    """자리가 좁은 표의 `(93%, 알약 종류)`. 바뀐 폴더만 읽은 백업은 그 말을, 다른 까닭으로 견주지 않았으면 None (툴팁에)."""

    if speed is not None and speed.verdict == KEPT:
        return verdict_chip(speed)
    if speed is None or speed.ratio is None:
        return None
    return i18n.t("rate.percent", percent=percent(speed.ratio)), VERDICT_CHIPS[speed.verdict]


def line(speed: Optional[Speed]) -> str:
    """한 줄로 - `파일 6,000만개 · 분당 110만개 · 7x16 (3개 함께) · 기대만큼 93%`. 아는 것만."""

    if speed is None or speed.count is None:
        return ""
    parts = [brief(speed)]
    if speed.level:
        note = level_note(speed)
        parts.append(f"{speed.level} ({note})" if note else speed.level)
    chip = verdict_chip(speed)
    return " · ".join(parts + ([chip[0]] if chip is not None else []))


def level_chip(speed: Optional[Speed]) -> Optional[Tuple[str, str]]:
    """그동안의 세기 `(7x16, 알약 종류)` - 안전장치가 낮춘 것이면 노랑. 모르면 None."""

    if speed is None or not speed.level:
        return None
    return speed.level, "tier_warn" if speed.lowered else "soft"


def level_note(speed: Optional[Speed]) -> str:
    """세기 곁의 말 - `7x16 에서 낮춤` · `시간의 60%` · `3개 함께` · `혼자`."""

    if speed is None or not speed.level:
        return ""
    if speed.lowered:
        return i18n.t("rate.level.lowered", top=speed.top)
    if 0 < speed.level_share < MOSTLY:
        return i18n.t("rate.level.share", percent=percent(speed.level_share))
    if not speed.together:
        return ""
    count = max(1, int(round(speed.together)))
    return i18n.t("rate.level.together", count=count) if count > 1 else i18n.t("rate.level.alone")


def level_tip(speed: Optional[Speed]) -> str:
    """세기 칸의 툴팁 - 처음 건 세기, 함께 읽은 계정, 세기마다 얼마 동안."""

    if speed is None or not speed.level:
        return ""
    lines = [i18n.t("rate.tip.level", level=speed.level, top=speed.top or speed.level)]
    if speed.together:
        lines.append(i18n.t("rate.tip.together", count=f"{speed.together:.1f}"))
    if speed.strengths:
        lines.append(_strengths_line(speed))
    if speed.held >= LEAST_SECONDS:
        lines.append(i18n.t("rate.tip.held", took=length_text(speed.held)))
    return "\n".join(lines)


def _strengths_line(speed: Speed) -> str:
    parts = sorted(speed.strengths.items(), key=lambda item: -item[1])
    return i18n.t("rate.tip.strengths", parts=" · ".join(
        f"{name} {length_text(seconds)}" for name, seconds in parts[:STRENGTHS_SHOWN]))


def tip(speed: Optional[Speed]) -> str:
    """툴팁 - 몇 개를 얼마 동안, 기대는 어디서 나왔나, 느리면 짐작되는 까닭."""

    if speed is None or not speed.known:
        return i18n.t("rate.tip.none")
    took = length_text(speed.seconds)
    if speed.read is None or (speed.note == KEPT and speed.folders is None):
        lines = [i18n.t("rate.tip.counted", files=format_count(speed.files), took=took)]
    else:
        key = "read" if speed.folders else "read_files"
        if speed.note == KEPT:
            key = "looked" if speed.read else "looked_same"
        lines = [i18n.t(f"rate.tip.{key}", files=format_count(speed.read), folders=format_count(speed.folders or 0), took=took,
                        rate=format_count(speed.folders_per_minute if speed.note == KEPT else speed.per_minute))]
    if speed.kept and speed.note != KEPT:
        lines.append(i18n.t("rate.tip.kept", files=format_count(speed.files), kept=format_count(speed.kept)))
    if speed.ratio is not None:
        tested = to_local(speed.tested)
        lines.append(i18n.t(
            "rate.tip.expected", expected=format_count(speed.expected_per_minute), percent=percent(speed.ratio),
            date=f"{tested:%m/%d}" if tested is not None else "?", host=speed.test_host or "?"))
        lines.append(i18n.t("rate.tip.normal", enough=percent(ENOUGH)))
    elif speed.note == KEPT:
        lines.append(i18n.t("rate.tip.kept_unknown" if speed.read is None else "rate.tip.kept_note",
                            files=format_count(speed.files)))
    elif speed.note:
        lines.append(i18n.t(f"rate.tip.{speed.note}"))
    if speed.usual is not None and speed.verdict in (USUAL, SLOW, CRAWL):
        lines.append(i18n.t("rate.tip.usual" if speed.verdict == USUAL else "rate.tip.not_usual",
                            percent=percent(speed.usual)))
    if speed.flat and speed.verdict in (USUAL, SLOW, CRAWL):
        lines.append(i18n.t("rate.tip.flat", count=format_count(speed.files // speed.folders)))
    if speed.strengths:
        lines.append(_strengths_line(speed))
    if speed.held >= LEAST_SECONDS:
        lines.append(i18n.t("rate.tip.held", took=length_text(speed.held)))
    again = speed.files - speed.count
    if speed.note != KEPT and again > speed.files * AGAIN_SHARE:
        lines.append(i18n.t("rate.tip.again", count=format_count(again)))
    if speed.rough:
        lines.append(i18n.t("rate.tip.rough"))
    if speed.so_far:
        lines.append(i18n.t("rate.tip.so_far"))
    return "\n".join(lines)


def code_token(story) -> str:
    """오류 보고 한 줄 끝 - `R<세기>-<기대의 몇 %, 가운데 계정>-<가장 느린 계정>`. 견줄 부하 시험이 없으면 `R7x16-x`,
    읽은 것을 모르면 빈 글 (`feedback` 이 푼다). 판정의 금(`ENOUGH` · `BARELY`)을 실기의 값으로 맞추려고 받는다."""

    speeds = [block.speed for block in (story.blocks if story is not None else ())
              if block.speed is not None and block.speed.known]
    if not speeds:
        return ""
    spent: Dict[str, float] = {}
    for speed in speeds:
        spent[speed.level] = spent.get(speed.level, 0.0) + speed.seconds
    level = max(spent, key=lambda name: spent[name]) or "x"
    ratios = [speed.ratio for speed in speeds if speed.ratio is not None]
    return f"R{level}-{percent(median(ratios))}-{percent(min(ratios))}" if ratios else f"R{level}-x"


# 그 세기로 이만큼은 돌았으면 '그 세기로 돌았다' 고 한다. 툴팁에 적는 세기의 수, 다시 읽은 몫을 말하기 시작하는 금.
MOSTLY = 0.9
STRENGTHS_SHOWN = 4
AGAIN_SHARE = 0.01
