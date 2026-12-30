"""쌓인 서버 부하 표본을 판단에 쓸 수 있는 모양으로 묶는다 (Qt 없음).

## 이것이 답하려는 질문

표본을 아무리 많이 쌓아도 그대로는 판단이 안 된다. 실제로 물어야 할 것은
셋뿐이다.

1. **낮에 상세 스캔을 돌려도 되나** - 낮 시간대에 이 서버가 이미 얼마나
   바쁜지, 남는 여유가 얼마인지.
2. **몇 갈래까지 동시에 돌려도 되나** - 갈래를 늘렸을 때 실제로 무엇이
   늘어났고 무엇이 안 늘어났는지.
3. **그때 누가 서버를 쓰고 있었나** - 부하가 우리 것인지 남의 것인지.

## 왜 '우리를 뺀 나머지'로 보는가

스캔을 돌려도 되는지 판단할 때 필요한 것은 우리가 쓴 양이 아니라 **남은
여유**다. 전체 사용률만 보면 우리 스캔이 만든 부하까지 "서버가 원래 바쁘다"로
읽혀서, 돌릴수록 못 돌릴 것 같아지는 이상한 결론이 나온다.

## 왜 시간대별로 자르는가

하루 평균은 아무 말도 안 해 준다. 낮 두 시와 새벽 세 시가 같은 서버일 리
없는데 평균은 그 둘을 섞어 버린다. 판단은 "내가 돌리려는 그 시간대"에
대해서만 뜻이 있다.

시간대는 **지역시간**으로 자른다. UTC 시간대로 자르면 사람이 아는 "오후"와
9시간 어긋난 칸이 나온다.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from . import i18n
from .formatting import to_local

# 이 값들은 '남의 부하'가 이미 높다고 볼 기준이다.
#
# 절대적인 선이 아니라 **이야기를 시작할 지점**이다. 코어가 32개인 서버에서
# busy 50% 는 절반이 놀고 있다는 뜻이라 스캔 하나 더 얹을 자리가 있다.
BUSY_CROWDED_PERCENT = 50.0
# 막힌 프로세스가 이만큼 있으면 I/O 가 이미 밀리는 중이다. CPU 와 달리 이쪽은
# 작은 수부터 뜻이 있다 - 하나라도 있으면 누군가는 기다리고 있는 것이다.
BLOCKED_CROWDED = 2.0


# 표본을 뜬 쪽 - `scan_store.SOURCE_COLLECTOR` · `SOURCE_SCAN` 과 같은 글자 (그쪽이 이 모듈을 부르므로 여기서는 안 부른다).
COLLECTOR = "collector"
SCAN = "scan"
# 스캔은 1분마다 (예전에는 2분마다) 표본을 뜬다 - 이만큼 안에 그런 표본이 있으면 그때 스캔이 돌고 있었다 (`usable`).
NEAR_SCAN_SECONDS = 150.0


def _text(row, name: str) -> str:
    """글자 칸 하나 - 없으면 빈 글."""

    if hasattr(row, "keys"):
        try:
            return str(row[name] or "")
        except (IndexError, KeyError):
            return ""
    return str(getattr(row, name, None) or "")


def _value(row, name: str) -> Optional[float]:
    """sqlite3.Row 든 dict 든 dataclass 든 같은 방식으로 읽는다."""

    if hasattr(row, "keys"):
        try:
            value = row[name]
        except (IndexError, KeyError):
            return None
    else:
        value = getattr(row, name, None)
    return None if value is None else float(value)


def others_cpu_percent(row) -> Optional[float]:
    """전체 CPU 사용률에서 우리 몫을 뺀 것 (머신 전체 용량 대비 %).

    우리 몫은 `top` 기준(코어 하나 = 100%)이라 코어 수로 나눠 기준을 맞춘다."""

    busy = _value(row, "cpu_busy_percent")
    if busy is None:
        return None
    ours = _value(row, "scan_cpu_percent")
    cpu_count = _value(row, "cpu_count")
    if ours is None or not cpu_count:
        return busy
    return max(0.0, busy - ours / cpu_count)


def ours_cpu_percent(row) -> Optional[float]:
    """우리 스캔이 쓴 CPU (머신 전체 용량 대비 %) - `others_cpu_percent` 가 빼는 그 몫."""

    ours = _value(row, "scan_cpu_percent")
    cpu_count = _value(row, "cpu_count")
    if ours is None or not cpu_count:
        return None
    return ours / cpu_count


def scan_was_running(row) -> bool:
    """이 표본을 뜰 때 우리 스캔이 돌고 있었나.

    수집기의 표본은 실행 번호가 붙은 것만이다. 판 2026.12.30.1 까지의 수집기는 **제 프로세스를 '우리 스캔' 으로 세어**
    스캔이 없던 새벽도 늘 '스캔 중' 이었다 - 부하 창의 '스캔 없을 때' 와 '가장 한가한 때' 가 실기에서 한 번도 안 나왔고,
    사용자는 수집기의 0.4% 를 스캔의 부하로 읽었다 (2026-12-30 "우리 부하가 너무 느슨한가")."""

    if _text(row, "run_id"):
        return True
    if _text(row, "source") == COLLECTOR:
        return False
    return bool(_value(row, "scan_process_count"))


def _from_old_collector(row) -> bool:
    """그 옛 수집기의 줄인가 - '우리 프로세스가 있었다' 면서 실행 번호가 없다 (이제 스캔이 없으면 0 이다)."""

    return (_text(row, "source") == COLLECTOR and not _text(row, "run_id")
            and bool(_value(row, "scan_process_count")))


def usable(rows: Sequence, runs: Sequence[Tuple[str, str]] = ()) -> Sequence:
    """옛 수집기가 **스캔이 도는 동안** 뜬 줄을 뺀 표본들 - 그 줄은 우리 스캔의 CPU 를 남의 작업으로 셌다.

    그때는 스캔이 스스로 1분마다 뜬 표본이 있으니 열여섯 벌에 하나를 빼도 잃는 것이 없다. 스캔이 없던 때의 옛 줄은
    맞는 값이라 둔다 ('스캔 없음' 으로 읽는다). 스캔의 표본은 30일 뒤에 지워지므로 그 앞은 `runs` - CPU 를 눈에 띄게 쓴
    실행들의 (시작, 끝) 으로 가린다."""

    old = [row for row in rows if _from_old_collector(row)]
    stamps = sorted(_text(row, "sampled_at") for row in rows if _text(row, "source") == SCAN) if old else []
    if not old or not (stamps or runs):
        return rows
    near = timedelta(seconds=NEAR_SCAN_SECONDS)
    beside = set()
    for row in old:
        moment = _parse(_text(row, "sampled_at"))
        if moment is None:
            continue
        # 시각은 모두 UTC 의 ISO 글이라 글자로 견준 차례가 시간 차례다
        moment = moment.astimezone(timezone.utc)
        index = bisect.bisect_left(stamps, (moment - near).isoformat())
        if index < len(stamps) and stamps[index] <= (moment + near).isoformat():
            beside.add(id(row))
        elif any(start <= moment.isoformat() <= end for start, end in runs):
            beside.add(id(row))
    return [row for row in rows if id(row) not in beside] if beside else rows


@dataclass
class Stat:
    """한 지표의 평균과 최고. 표본이 없으면 둘 다 None."""

    average: Optional[float] = None
    peak: Optional[float] = None
    samples: int = 0

    @classmethod
    def of(cls, values: Sequence[float]) -> "Stat":
        clean = [value for value in values if value is not None]
        if not clean:
            return cls()
        return cls(
            average=sum(clean) / len(clean), peak=max(clean), samples=len(clean)
        )


@dataclass
class Bucket:
    """한 묶음(시간대 하나, 또는 '스캔 중')의 요약."""

    label: str
    samples: int = 0
    # 우리를 뺀 나머지가 쓴 CPU. 판단에 직접 쓰이는 값이라 맨 앞에 둔다.
    others_cpu: Stat = field(default_factory=Stat)
    cpu_busy: Stat = field(default_factory=Stat)
    cpu_iowait: Stat = field(default_factory=Stat)
    load_avg: Stat = field(default_factory=Stat)
    blocked: Stat = field(default_factory=Stat)
    blocked_others: Stat = field(default_factory=Stat)
    memory_used: Stat = field(default_factory=Stat)
    nfs_ops: Stat = field(default_factory=Stat)
    # 이 묶음의 표본 중 우리 스캔이 돌고 있던 것의 수. 낮 시간대 프로파일을
    # 읽을 때 "이 숫자에 우리가 섞여 있나"를 먼저 알아야 한다.
    scan_samples: int = 0
    # 우리 스캔이 얹은 CPU (머신 대비 %) - **스캔이 돌던 표본만**. 시간대 평균에 안 돌던
    # 표본까지 섞으면 "돌 때 얼마나 얹나" 가 묽어진다.
    ours_cpu: Stat = field(default_factory=Stat)
    blocked_ours: Stat = field(default_factory=Stat)

    @property
    def scan_free(self) -> bool:
        """우리 스캔이 전혀 안 돌던 묶음인가 - 순수한 '평소' 모습."""

        return self.scan_samples == 0

    @property
    def crowded(self) -> bool:
        """이미 붐비는 시간대인가."""

        if self.blocked_others.average is not None:
            if self.blocked_others.average >= BLOCKED_CROWDED:
                return True
        average = self.others_cpu.average
        return average is not None and average >= BUSY_CROWDED_PERCENT


# 묶음 요약의 지표 - (Bucket 칸, 표본 한 벌에서 꺼내는 셈, 우리 스캔이 돌던 표본만 세나).
# 표본을 다 읽어 셈하는 쪽(`summarize`)과 날마다 합으로 묶어 두는 쪽(`Sums`,
# `scan_store.server_days`)이 이 목록 하나를 같이 쓴다 - 따로 두면 둘이 다른 답을 낸다.
SUM_METRICS = (
    ("others_cpu", others_cpu_percent, False),
    ("cpu_busy", lambda row: _value(row, "cpu_busy_percent"), False),
    ("cpu_iowait", lambda row: _value(row, "cpu_iowait_percent"), False),
    ("load_avg", lambda row: _value(row, "load_avg_1m"), False),
    ("blocked", lambda row: _value(row, "procs_blocked"), False),
    ("blocked_others", lambda row: _value(row, "blocked_others"), False),
    ("memory_used", lambda row: _value(row, "memory_used_percent"), False),
    ("nfs_ops", lambda row: _value(row, "nfs_ops_per_second"), False),
    # 우리 스캔이 얹은 것 - 스캔이 돌던 표본만 (안 돌던 표본까지 섞으면 묽어진다).
    ("ours_cpu", ours_cpu_percent, True),
    ("blocked_ours", lambda row: _value(row, "blocked_ours"), True),
)

WITH_SCAN_LABEL = "스캔 중"
WITHOUT_SCAN_LABEL = "스캔 없음"


def hour_label(hour: int) -> str:
    return i18n.t("load.days.hour", hour=f"{hour:02d}")


@dataclass
class Sums:
    """표본 묶음의 합 - 평균을 합과 개수로 들고 있어 묶음끼리 더해도 `summarize` 와 같은 답.

    `values` 는 지표마다 `[합, 개수, 최고]` (값이 하나도 없던 지표는 없다)."""

    samples: int = 0
    scan_samples: int = 0
    values: Dict[str, List[float]] = field(default_factory=dict)
    # 스캔이 스스로 뜬 표본들이 잰 시간의 합 (초) - 그 한 시간 가운데 얼마 동안 돌았나 (`HourLoad.share`)
    scan_seconds: float = 0.0

    def add_row(self, row) -> None:
        scanning = scan_was_running(row)
        self.samples += 1
        self.scan_samples += int(scanning)
        if _text(row, "source") == SCAN:
            self.scan_seconds += _value(row, "interval_seconds") or 0.0
        for name, read, scanning_only in SUM_METRICS:
            if scanning_only and not scanning:
                continue
            value = read(row)
            if value is not None:
                self.add(name, value, 1, value)

    def add(self, name: str, total: float, count: int, peak: float) -> None:
        if not count:
            return
        current = self.values.get(name)
        if current is None:
            self.values[name] = [total, count, peak]
            return
        current[0] += total
        current[1] += count
        current[2] = max(current[2], peak)

    def merge(self, other: "Sums") -> None:
        self.samples += other.samples
        self.scan_samples += other.scan_samples
        self.scan_seconds += other.scan_seconds
        for name, (total, count, peak) in other.values.items():
            self.add(name, total, count, peak)

    def mean(self, name: str) -> Optional[float]:
        """그 지표의 평균 - 표본이 없으면 None."""

        total, count, _peak = self.values.get(name) or (0.0, 0, None)
        return total / count if count else None

    def bucket(self, label: str = "") -> Bucket:
        bucket = Bucket(label=label, samples=self.samples, scan_samples=self.scan_samples)
        for name, (total, count, peak) in self.values.items():
            setattr(bucket, name, Stat(average=total / count, peak=peak, samples=count))
        return bucket


HOUR_SECONDS = 3600.0
# 날짜별 막대로 보는 것 (`HourLoad.stack`)
MEASURE_CPU = "cpu"
MEASURE_NFS = "nfs"
MEASURE_WAIT = "wait"
MEASURES = (MEASURE_CPU, MEASURE_NFS, MEASURE_WAIT)


def round_scale(value: float) -> float:
    """막대 눈금의 끝 - 가장 큰 값을 담는 가장 작은 둥근 수 (1 · 2 · 3 · 4 · 5 · 6 · 8 · 10 의 10배수들)."""

    unit = 1.0
    while value > 10 * unit:
        unit *= 10
    return next(step * unit for step in (1, 2, 3, 4, 5, 6, 8, 10) if value <= step * unit)


@dataclass
class HourLoad:
    """어느 날의 한 시간 - 값은 **그 한 시간 전체의 평균**이다 (부하 창의 날짜별 막대).

    스캔은 1분마다, 수집기는 15분마다 표본을 뜬다. 표본 수대로 평균하면 스캔이 24분 돌고 끝난 시간이 거의 내내 돈 것처럼
    나온다 - 스캔이 돈 때와 안 돈 때를 **시간으로** 섞는다 (`share`)."""

    with_scan: Sums = field(default_factory=Sums)
    without: Sums = field(default_factory=Sums)
    whole: float = HOUR_SECONDS        # 그 시간이 지금까지 지난 만큼 (초) - 지금 시간은 아직 덜 지났다

    @property
    def samples(self) -> int:
        return self.with_scan.samples + self.without.samples

    @property
    def share(self) -> float:
        """그 시간 가운데 스캔이 돈 몫 (0~1)."""

        if not self.with_scan.samples:
            return 0.0
        if not self.without.samples:
            return 1.0
        if self.with_scan.scan_seconds:
            return min(1.0, self.with_scan.scan_seconds / self.whole)
        return self.with_scan.samples / self.samples

    def parts(self, name: str) -> Tuple[Optional[float], Optional[float]]:
        """`(스캔이 돈 동안의 몫, 안 돈 동안의 몫)` - 더하면 그 한 시간의 평균. 못 쟀으면 둘 다 None."""

        scanning, idle = self.with_scan.mean(name), self.without.mean(name)
        if scanning is None and idle is None:
            return None, None
        share = 1.0 if idle is None else (0.0 if scanning is None else self.share)
        return share * (scanning or 0.0), (1.0 - share) * (idle or 0.0)

    def cpu(self) -> Tuple[Optional[float], Optional[float]]:
        """`(우리 스캔, 다른 작업)` 이 쓴 CPU - 장비 전체 대비 %, 그 한 시간의 평균."""

        others = self.parts("others_cpu")
        if others[0] is None:
            return None, None
        return self.share * (self.with_scan.mean("ours_cpu") or 0.0), sum(others)

    def stack(self, measure: str) -> Tuple[Optional[float], Optional[float]]:
        """막대 하나의 두 몫 (아래, 위) - 더하면 그 한 시간의 평균. 못 쟀으면 둘 다 None.

        CPU · I/O 대기는 `(우리 스캔, 다른 작업)`. NFS 요청은 누가 보냈는지 커널이 안 가르므로
        `(스캔이 도는 동안의 몫, 안 도는 동안의 몫)` 이다."""

        if measure == MEASURE_CPU:
            return self.cpu()
        if measure == MEASURE_NFS:
            return self.parts("nfs_ops")
        others = self.parts("blocked_others")
        if others[0] is None:
            return None, None
        return self.share * (self.with_scan.mean("blocked_ours") or 0.0), sum(others)

    def bucket(self, label: str = "") -> Bucket:
        """시간대 표의 한 줄."""

        return mean_hour([self], label)


def mean_hour(loads: Sequence[HourLoad], label: str = "") -> Bucket:
    """같은 시간대의 여러 날을 한 줄로 - **날마다 같은 무게**. 우리 스캔의 것은 도는 동안의 평균.

    표본 수로 평균하면 스캔이 1분마다 뜬 조용한 토요일(한 시간 60벌)이 15분마다 뜬 바쁜 평일(4벌)을 열다섯 배로 눌러,
    평일 14시의 20% 가 5% 로 보였다 (2026-12-30). 최고 · 표본 수는 모은 그대로."""

    sums = Sums()
    for load in loads:
        sums.merge(load.with_scan)
        sums.merge(load.without)
    bucket = sums.bucket(label)
    for name, _read, scanning_only in SUM_METRICS:
        total = weights = 0.0
        for load in loads:
            if scanning_only:
                weight, value = load.share * load.whole, load.with_scan.mean(name)
            else:
                first, second = load.parts(name)
                weight, value = load.whole, None if first is None else first + second
            if value is not None:
                total += weight * value
                weights += weight
        if weights:
            getattr(bucket, name).average = total / weights
    return bucket


@dataclass
class DayLoad:
    """어느 날(지역시간) 하루 - 시간마다 `HourLoad`. 표본이 없던 시간은 없다."""

    day: date
    hours: Dict[int, HourLoad] = field(default_factory=dict)

    @property
    def samples(self) -> int:
        return sum(hour.samples for hour in self.hours.values())

    @property
    def scan_seconds(self) -> float:
        """그날 이 장비에서 스캔이 돈 시간 (초)."""

        return sum(hour.share * hour.whole for hour in self.hours.values())

    def scan_cpu(self) -> Optional[float]:
        """그날 스캔이 **도는 동안** 우리가 쓴 CPU (장비 전체 대비 %). 안 돌았으면 None."""

        sums = Sums()
        for hour in self.hours.values():
            sums.merge(hour.with_scan)
        return sums.mean("ours_cpu")

    def others(self) -> Tuple[Optional[float], Optional[int], Optional[float]]:
        """`(다른 작업의 하루 평균, 가장 바빴던 시, 그 시의 값)` - 시간마다 같은 무게로."""

        values = {hour: load.cpu()[1] for hour, load in self.hours.items()}
        values = {hour: value for hour, value in values.items() if value is not None}
        if not values:
            return None, None, None
        top = max(values, key=lambda hour: values[hour])
        return sum(values.values()) / len(values), top, values[top]

    def buckets(self) -> List[Bucket]:
        return [self.hours[hour].bucket(hour_label(hour)) for hour in sorted(self.hours)]


def range_start(days: int, now: Optional[datetime] = None, tz=None) -> str:
    """'최근 N일' 의 시작 - 오늘을 넣어 N일, 첫날 0시(지역시간)부터. 날짜마다 한 줄이라 첫날도 온전하게."""

    moment = (now or datetime.now(timezone.utc)).astimezone(tz)
    first = moment.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=max(1, days) - 1)
    return first.astimezone(timezone.utc).isoformat()


def summarize(rows: Sequence, label: str = "") -> Bucket:
    """표본 묶음 하나를 요약한다."""

    sums = Sums()
    for row in rows:
        sums.add_row(row)
    return sums.bucket(label)


def hourly_profile(rows: Sequence, tz=None) -> List[Bucket]:
    """지역시간 기준 시간대별 요약 (표본이 있는 시간대만, 0시부터) - 여러 날은 날마다 같은 무게로 (`mean_hour`).

    하루 평균이 아니라 시간대별로 보는 이유: 낮 두 시와 새벽 세 시가 같은
    서버일 리 없는데 평균은 그 둘을 섞는다. 판단은 "내가 돌리려는 그 시간대"에
    대해서만 뜻이 있다."""

    hours: Dict[int, Dict[date, HourLoad]] = {}
    for row in usable(rows):
        moment = to_local(_stamp(row), tz)
        if moment is None:
            continue
        load = hours.setdefault(moment.hour, {}).setdefault(moment.date(), HourLoad())
        (load.with_scan if scan_was_running(row) else load.without).add_row(row)
    return [mean_hour(list(hours[hour].values()), hour_label(hour)) for hour in sorted(hours)]


def _stamp(row):
    if hasattr(row, "keys"):
        try:
            return row["sampled_at"]
        except (IndexError, KeyError):
            return None
    return getattr(row, "sampled_at", None)


def split_by_scan(rows: Sequence) -> Dict[str, Bucket]:
    """스캔이 돌 때와 안 돌 때를 갈라 요약한다.

    "스캔이 서버를 얼마나 흔드나"에 답하는 가장 곧은 방법이다 - 같은 서버의
    두 상태를 나란히 놓는 것."""

    with_scan, without = [], []
    for row in usable(rows):
        (with_scan if scan_was_running(row) else without).append(row)
    return {
        "with_scan": summarize(with_scan, label=WITH_SCAN_LABEL),
        "without_scan": summarize(without, label=WITHOUT_SCAN_LABEL),
    }


@dataclass
class Verdict:
    """이 시간대에 스캔을 얹어도 되겠는가 - 그리고 왜."""

    label: str
    room: bool
    reason: str
    others_cpu: Optional[float] = None
    blocked_others: Optional[float] = None
    samples: int = 0


def daytime_verdict(bucket: Bucket) -> Verdict:
    """묶음 하나를 보고 '여유가 있나'를 말한다.

    **판단을 대신하지 않고 근거를 함께 준다.** 표본이 적으면 그 사실부터
    말한다 - 두세 벌로 "여유 있음"이라고 하면 그것은 측정이 아니라 추측이다.
    """

    if bucket.samples < 4:
        return Verdict(
            label=bucket.label,
            room=False,
            reason="표본이 모자랍니다",
            samples=bucket.samples,
        )
    others = bucket.others_cpu.average
    blocked = bucket.blocked_others.average
    if bucket.crowded:
        if blocked is not None and blocked >= BLOCKED_CROWDED:
            reason = "이미 I/O 를 기다리는 작업이 있습니다"
        else:
            reason = "다른 작업이 CPU 를 이미 쓰고 있습니다"
        return Verdict(bucket.label, False, reason, others, blocked, bucket.samples)
    return Verdict(
        bucket.label, True, "여유가 있습니다", others, blocked, bucket.samples
    )


def quietest_hours(
    buckets: Sequence[Bucket], limit: int = 3, scan_free_only: bool = True
) -> List[Bucket]:
    """스캔을 얹기 좋은 시간대부터.

    기본으로 **우리 스캔이 돌던 시간대는 뺀다.** 새벽 세 시가 한가한 것은
    당연한데, 그 시간대는 이미 우리가 쓰고 있어서 "여기에 더 얹으세요"라는
    추천이 되지 않는다. 이 목록이 답해야 하는 것은 "지금 아무도 안 쓰는
    시간이 언제인가"이므로 섞인 칸은 근거가 못 된다.

    표본이 모자란 시간대도 뺀다 - 두세 벌로 고른 "가장 한가한 때"는 측정이
    아니라 우연이다."""

    ranked = [
        item
        for item in buckets
        if item.others_cpu.average is not None
        and item.samples >= 4
        and (item.scan_free or not scan_free_only)
    ]
    ranked.sort(key=lambda item: (item.others_cpu.average or 0.0))
    return ranked[:limit]


# ---------------------------------------------------------------------------
# 창이 비었을 때 - 왜인가
# ---------------------------------------------------------------------------
#
# 실기에서 '서버 부하' 창이 몇 주째 '아직 부하 표본이 없습니다' 였다. 그 한 문장은
# 수집기가 안 돈 것인지, 재다 실패한 것인지, 스캔 DB 가 잠겨 건너뛴 것인지, cron 이
# 옛 판을 부르는 것인지, 표본은 있는데 고른 기간 밖인지를 가르지 못했다 - 화면을
# 찍어 보내도 까닭을 알 수 없었다.
#
# 수집기는 바퀴마다 표본을 어떻게 했는지 한 마디를 남긴다 (`view/cycle.json` 의
# `server_sample`, `cycle._Stopwatch`). 그것을 표에 실제로 있는 것, df 표본의 시각과
# 견준다.

# 마지막 수집이 표본을 어떻게 했나 (`cycle.json` 의 한 마디를 가른 것).
OUTCOME_SAVED = "saved"
OUTCOME_NO_PROC = "no_proc"               # 그 장비에 /proc 이 없다
OUTCOME_BLANK = "blank"                   # CPU·load 를 못 읽어 버렸다
OUTCOME_LOCKED = "locked"                 # 스캔 DB 가 잠겨 건너뛰었다
OUTCOME_MEASURE_FAILED = "measure_failed"
OUTCOME_SAVE_FAILED = "save_failed"
OUTCOME_UNKNOWN = "unknown"               # 모르는 말 - 그대로 보인다
OUTCOME_NONE = "none"                     # 말이 없다 (그 말을 남기기 전 판)

# `cycle.run_collection_cycle` 이 쓰는 말의 머리. 그쪽 글을 바꾸면 여기도 (시험이 진짜
# 수집 한 바퀴의 말로 가른다).
_OUTCOME_PREFIXES = (
    ("저장 (", OUTCOME_SAVED),
    ("잴 수 없음", OUTCOME_NO_PROC),
    ("빈 표본", OUTCOME_BLANK),
    ("스캔 DB 잠김", OUTCOME_LOCKED),
    ("측정 실패", OUTCOME_MEASURE_FAILED),
    ("저장 실패", OUTCOME_SAVE_FAILED),
)

# 빈 까닭. 위의 OUTCOME_* (저장 말고) 도 그대로 까닭이 된다.
EMPTY_OUT_OF_RANGE = "out_of_range"       # 표본은 있는데 고른 기간 밖
EMPTY_NOT_COLLECTED = "not_collected"     # 이 데이터 폴더에서 수집이 돈 흔적이 없다
EMPTY_OLD_COLLECTOR = "old_collector"     # df 는 모이는데 그 수집기가 말을 안 남긴다
EMPTY_GONE = "gone"                       # 저장했다는데 표에 한 벌도 없다


def outcome_kind(text: Optional[str]) -> str:
    if not text:
        return OUTCOME_NONE
    for prefix, kind in _OUTCOME_PREFIXES:
        if text.startswith(prefix):
            return kind
    return OUTCOME_UNKNOWN


@dataclass
class EmptyReason:
    kind: str
    outcome: str = ""                     # 마지막 수집이 남긴 말 그대로
    outcome_kind: str = OUTCOME_NONE
    collected_at: Optional[str] = None    # 그 수집이 끝난 때 (ISO, UTC)
    host: str = ""                        # 그 수집이 돈 장비
    total: int = 0                        # 기간과 상관없이 쌓인 표본 수
    newest_at: Optional[str] = None       # 가장 최근 표본
    df_at: Optional[str] = None           # 가장 최근 df 표본 (누가 모았든)
    pending: int = 0                      # 스캔 DB 가 잠겨 미뤄 둔 표본 (`cycle.read_pending_samples`)


def _parse(stamp) -> Optional[datetime]:
    if not stamp:
        return None
    try:
        moment = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def why_empty(timing: Optional[dict], total: int, newest_at: Optional[str],
              df_at: Optional[str] = None, interval_seconds: int = 900) -> EmptyReason:
    """고른 기간에 표본이 없을 때 그 까닭.

    - `timing` - `cycle.read_timing` (마지막 수집 한 바퀴의 기록, 없으면 None).
    - `total`, `newest_at` - `scan_store.server_sample_overview`.
    - `df_at` - `store.newest_collected_at`. 이 판의 수집은 df 를 남기면 반드시
      `cycle.json` 도 남긴다 (창의 '지금 df' 는 df 를 남기지 않는다). df 가 그 기록보다
      한 간격 넘게 새것이면 그 df 를 모은 것은 이 판이 아니다 - cron 이 옛 자리의 옛
      판을 부르는 경우다. 그 판은 표본을 안 남기거나 이 판과 다르게 남긴다."""

    reason = EmptyReason(kind=EMPTY_NOT_COLLECTED, total=total, newest_at=newest_at, df_at=df_at)
    if timing:
        reason.outcome = str(timing.get("server_sample") or "")
        reason.collected_at = timing.get("finished_at")
        reason.host = str(timing.get("host") or "")
    reason.outcome_kind = outcome_kind(reason.outcome) if timing else OUTCOME_NONE

    df_moment, cycle_moment = _parse(df_at), _parse(reason.collected_at)
    if df_moment is not None and (
            cycle_moment is None or df_moment - cycle_moment > timedelta(seconds=interval_seconds)):
        reason.kind = EMPTY_OLD_COLLECTOR
    elif total:
        reason.kind = EMPTY_OUT_OF_RANGE
    elif not timing:
        reason.kind = EMPTY_NOT_COLLECTED
    elif reason.outcome_kind == OUTCOME_NONE:
        reason.kind = EMPTY_OLD_COLLECTOR
    elif reason.outcome_kind == OUTCOME_SAVED:
        reason.kind = EMPTY_GONE
    else:
        reason.kind = reason.outcome_kind
    return reason


def age_seconds(stamp, now: Optional[datetime] = None) -> Optional[float]:
    moment = _parse(stamp)
    if moment is None:
        return None
    now = now or datetime.now(timezone.utc)
    return max(0.0, (now - moment).total_seconds())
