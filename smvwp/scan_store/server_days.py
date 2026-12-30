"""서버 부하 창이 읽는 작업 · 마운트 요약을 날마다 묶어 둔다.

## 왜

'서버 부하 · 세기' 창은 고른 기간(기본 30일) 동안 서버를 쓴 작업과 마운트를 보인다
(`busiest_processes`, `mount_activity`). 표본마다 상위 프로세스 10개와 마운트마다 한 줄이
남고, 스캔 중에는 그 표본이 1분마다다. 30일이면 프로세스 줄만 수십만이라, NFS 위에서 그것을
GROUP BY 로 두 번(전부 · 우리 것) 훑느라 창이 한참 걸려 떴다 (2026-12-08 실기 "부하 세기
메뉴가 너무 늦게 뜬다"). 그동안 쥔 읽기 잠금은 스캔의 커밋도 세운다.

## 어떻게

지난 날의 표본은 다시 바뀌지 않는다. 수집기가 하루에 (작업 · 마운트마다) 한 줄씩 묶어 두고
(`roll_days`), 창은 묶은 날은 묶음에서, 오늘 · 범위 첫날(일부만) · 아직 안 묶은 날만 원래
표에서 읽어 합친다 (`jobs`, `mounts`). 평균은 합과 개수로 남겨야 날끼리 합칠 수 있다.

- 날은 UTC 날짜다 (`sampled_at` 앞 10자). 창의 기간은 '지금부터 N일' 이라 날 경계와 상관없다.
- 잠겨 미뤄 뒀던 표본이 늦게 들어오면 그날의 표본 수가 달라진다 - 최근 `RECHECK_DAYS` 일은
  묶을 때마다 수를 견줘 다시 묶는다 (색인만 세므로 싸다).
- 표본을 지울 때(`prune_server_samples`) 같은 날 · 같은 출처의 묶음도 지운다 (`prune`).

창의 '스캔 중 · 없음' 과 '시간대별' 표도 그 뒤 같은 길로 (`profile`) - 30일치 표본을 한 줄씩(최대
20만 벌) 읽어 파이썬으로 셈하느라 창 읽기가 5초를 넘었다 (2026-12-11 실기 `[SM V1211.2 W-DVGR0]`).
날마다 (UTC 시 · 출처 · 우리 스캔이 돌던 표본인가) 한 줄에 지표마다 합 · 개수 · 최고를 남기고
(`loadreport.Sums` - 표본을 다 읽어 셈한 것과 같은 답), 창은 UTC 시를 지역시간으로 바꿔 모은다.
한 시간 단위 시차(한국)면 표본마다 바꾼 것과 같다 - 30분 단위 시차면 시간대가 30분 밀린다.
"""

from __future__ import annotations

import posixpath
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .. import loadreport
from ..formatting import to_local
from .db import utc_now_iso

# 늦게 들어온 표본을 찾아 다시 묶는 최근 날 수.
RECHECK_DAYS = 7
# 시간대 묶음의 규칙 번호 - '스캔 중' 을 가르는 법이 바뀌면 올린다. 다른 번호(와 없는 것)로 묶은 날은 원래 표에서 읽고,
# 수집기 · `prepare` 가 다시 묶는다. 2: 수집기 자신은 스캔이 아니다 (2026-12-30, `loadreport.scan_was_running`).
HOURS_RULE = 2
# 이만큼 (장비 전체의 %) 쓴 스캔이면, 스캔인지 남의 작업인지 모르는 옛 줄을 버린다 - 그 아래면 남의 작업으로 둬도 값이 거의 맞다.
HEAVY_RUN_PERCENT = 3.0

_JOB_SUMS = (
    "COUNT(*), SUM(p.cpu_percent), COUNT(p.cpu_percent), MAX(p.cpu_percent), "
    "MAX(p.rss_kb), MAX(p.cmdline)"
)
_MOUNT_SUMS = (
    "COUNT(*), SUM(m.ops), SUM(m.ops_per_second), COUNT(m.ops_per_second), "
    "MAX(m.ops_per_second), SUM(m.read_bytes), SUM(m.avg_rtt_ms), COUNT(m.avg_rtt_ms), "
    "MAX(m.avg_rtt_ms), SUM(m.avg_queue_ms), COUNT(m.avg_queue_ms), MAX(m.queue_share)"
)
_JOB_FIELDS = ("samples", "cpu_sum", "cpu_n", "cpu_peak", "rss_peak", "cmdline")
_MOUNT_FIELDS = ("samples", "total_ops", "ops_sum", "ops_n", "ops_peak", "read_bytes",
                 "rtt_sum", "rtt_n", "rtt_peak", "queue_sum", "queue_n", "queue_share_peak")
# 합칠 때 - 더하는 칸과 큰 것을 고르는 칸.
_PEAKS = {"cpu_peak", "rss_peak", "cmdline", "ops_peak", "rtt_peak", "queue_share_peak"}


def _day(text: str) -> str:
    return str(text)[:10]


def _next(day: str) -> str:
    return (date.fromisoformat(day) + timedelta(days=1)).isoformat()


def _today(now: Optional[datetime]) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date().isoformat()


def _count(conn, day: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM server_samples WHERE sampled_at >= ? AND sampled_at < ?",
        (day, _next(day)),
    ).fetchone()[0]


# 시간대 묶음이 읽는 표본 칸 - 시각 · 출처와 `loadreport.SUM_METRICS` 가 꺼내는 것.
_HOUR_SAMPLE_COLUMNS = (
    "sampled_at", "source", "run_id", "interval_seconds", "cpu_count", "cpu_busy_percent", "cpu_iowait_percent",
    "load_avg_1m", "procs_blocked", "blocked_ours", "blocked_others", "memory_used_percent",
    "scan_cpu_percent", "scan_process_count", "nfs_ops_per_second",
)


def _hour_fields() -> Tuple[str, ...]:
    """`server_daily_hours` 의 지표 칸 - 지표마다 합 · 개수 · 최고."""

    return tuple(f"{name}_{part}" for name, _read, _only in loadreport.SUM_METRICS
                 for part in ("sum", "n", "peak"))


def _utc_hour(stamp) -> Tuple[str, int]:
    """(UTC 날, UTC 시). 시각을 못 읽으면 시는 -1 - 시간대별에는 안 들고 스캔 중 · 없음에만
    (`loadreport.hourly_profile` 이 못 읽은 표본을 건너뛰는 것과 같다)."""

    moment = to_local(stamp, timezone.utc)
    if moment is None:
        return _day(stamp), -1
    return moment.date().isoformat(), moment.hour


def _hour_rows(conn, where: str, params) -> list:
    return conn.execute(
        "SELECT " + ", ".join("s." + column for column in _HOUR_SAMPLE_COLUMNS) + " "
        "FROM server_samples s WHERE " + where, params,
    ).fetchall()


def _heavy_runs(conn, since: str, until: Optional[str]) -> List[Tuple[str, str]]:
    """그 구간에 걸친, 장비 CPU 를 `HEAVY_RUN_PERCENT` 넘게 쓴 스캔 실행들의 (시작, 끝) - `loadreport.usable` 에."""

    return [(row[0], row[1]) for row in conn.execute(
        "SELECT started_at, ended_at FROM scan_runs WHERE cpu_system_percent_avg >= ? AND ended_at >= ?"
        + (" AND started_at < ?" if until else ""), (HEAVY_RUN_PERCENT, since) + ((until,) if until else ()))]


def _hour_sums(rows, runs=()) -> Dict[Tuple[str, int, str, int], "loadreport.Sums"]:
    """표본 줄들을 (UTC 날, UTC 시, 출처, 스캔 중) 마다 합으로."""

    groups: Dict[Tuple[str, int, str, int], loadreport.Sums] = {}
    for row in loadreport.usable(rows, runs):
        day, hour = _utc_hour(row["sampled_at"])
        key = (day, hour, row["source"], int(loadreport.scan_was_running(row)))
        sums = groups.get(key)
        if sums is None:
            sums = groups[key] = loadreport.Sums()
        sums.add_row(row)
    return groups


def _hour_values(sums: "loadreport.Sums") -> tuple:
    out: list = []
    for name, _read, _only in loadreport.SUM_METRICS:
        total, count, peak = sums.values.get(name) or (None, 0, None)
        out += [total, count, peak]
    return tuple(out)


def _roll(conn, day: str, samples: int, hours_only: bool = False) -> None:
    """그날 하나를 (다시) 묶는다 - 묶음은 먼저 읽고, 쓰기는 짧은 트랜잭션 하나.

    `hours_only` 면 시간대 묶음만 - 작업 · 마운트는 그대로 맞는 날 (.11.3 까지 묶은 날).

    예전에는 지운 뒤 `INSERT … SELECT … GROUP BY` 로 묶어, 하루치 표본을 NFS 에서 읽는 내내 쓰기
    잠금을 쥐었다 - 그사이 수집 · `prepare` 의 쓰기가 기다리다 "database is locked" 가 났다
    (2026-12-09 실기 `[SM W-E1X23-VEJHJ E-J8MG2-DXHK6-5K8X5-OE]`). 이제 GROUP BY 는 트랜잭션 밖에서
    (읽기만) 하고, 잠금은 지우고 넣는 동안만 쥔다."""

    end = _next(day)
    # 시간대 - 이 날로 고른 표본을 이 날 줄로 (시각의 앞 10자가 UTC 날이 아닌 이상한 줄도).
    hours: Dict[Tuple[int, str, int], loadreport.Sums] = {}
    for (_day_of, hour, source, scanning), sums in _hour_sums(
            _hour_rows(conn, "s.sampled_at >= ? AND s.sampled_at < ?", [day, end]),
            _heavy_runs(conn, day, end)).items():
        hours.setdefault((hour, source, scanning), loadreport.Sums()).merge(sums)
    hour_cols = ("day", "hour", "source", "scanning", "samples", "rule", "scan_seconds") + _hour_fields()
    hour_rows = [(day, hour, source, scanning, sums.samples, HOURS_RULE, sums.scan_seconds) + _hour_values(sums)
                 for (hour, source, scanning), sums in hours.items()]
    hour_sql = (f"INSERT INTO server_daily_hours ({', '.join(hour_cols)}) "
                f"VALUES ({', '.join('?' * len(hour_cols))})")
    if hours_only:
        conn.execute("DELETE FROM server_daily_hours WHERE day = ?", (day,))
        conn.executemany(hour_sql, hour_rows)
        conn.commit()
        return
    jobs = conn.execute(
        "SELECT s.source, COALESCE(p.user_name, ''), p.comm, p.is_ours, " + _JOB_SUMS + " "
        "FROM server_sample_processes p JOIN server_samples s ON s.id = p.sample_id "
        "WHERE s.sampled_at >= ? AND s.sampled_at < ? "
        "GROUP BY s.source, COALESCE(p.user_name, ''), p.comm, p.is_ours",
        (day, end),
    ).fetchall()
    mounts = conn.execute(
        "SELECT s.source, m.mount_point, COALESCE(m.device, ''), " + _MOUNT_SUMS + " "
        "FROM server_sample_mounts m JOIN server_samples s ON s.id = m.sample_id "
        "WHERE s.sampled_at >= ? AND s.sampled_at < ? "
        "GROUP BY s.source, m.mount_point, COALESCE(m.device, '')",
        (day, end),
    ).fetchall()
    job_cols = ("day", "source", "user_name", "comm", "is_ours") + _JOB_FIELDS
    mount_cols = ("day", "source", "mount_point", "device") + _MOUNT_FIELDS
    conn.execute("DELETE FROM server_daily_jobs WHERE day = ?", (day,))
    conn.execute("DELETE FROM server_daily_mounts WHERE day = ?", (day,))
    conn.executemany(
        f"INSERT INTO server_daily_jobs ({', '.join(job_cols)}) VALUES ({', '.join('?' * len(job_cols))})",
        [(day, *tuple(row)) for row in jobs],
    )
    conn.executemany(
        f"INSERT INTO server_daily_mounts ({', '.join(mount_cols)}) "
        f"VALUES ({', '.join('?' * len(mount_cols))})",
        [(day, *tuple(row)) for row in mounts],
    )
    conn.execute("DELETE FROM server_daily_hours WHERE day = ?", (day,))
    conn.executemany(hour_sql, hour_rows)
    conn.execute(
        "INSERT OR REPLACE INTO server_daily_done (day, samples, rolled_at) VALUES (?, ?, ?)",
        (day, samples, utc_now_iso()),
    )
    conn.commit()


def roll_days(conn: sqlite3.Connection, now: Optional[datetime] = None,
              max_days: Optional[int] = None) -> int:
    """오늘(UTC) 전의 날 중 안 묶은 날과, 최근 날 중 표본 수가 바뀐 날을 묶는다. 묶은 날 수.

    날마다 커밋한다 - 쓰기 잠금을 하루치 동안만 쥔다. `max_days` 면 그만큼만 (수집기는 한 번에
    조금씩, `prepare` 는 전부)."""

    today = _today(now)
    done = {row["day"]: row["samples"] for row in conn.execute(
        "SELECT day, samples FROM server_daily_done")}
    # 시간대 묶음이 없는 날 (.11.3 까지 묶은 날은 작업 · 마운트만 있다) 과 옛 규칙으로 묶은 날은 다시 묶는다.
    hours_done = {row[0] for row in conn.execute(
        "SELECT DISTINCT day FROM server_daily_hours WHERE rule = ?", (HOURS_RULE,))}
    days = [row[0] for row in conn.execute(
        "SELECT DISTINCT substr(sampled_at, 1, 10) FROM server_samples WHERE sampled_at < ? "
        "ORDER BY 1 DESC", (today,))]
    recheck_from = (date.fromisoformat(today) - timedelta(days=RECHECK_DAYS)).isoformat()
    rolled = 0
    for day in days:
        if max_days is not None and rolled >= max_days:
            break
        if day in done and day in hours_done and day < recheck_from:
            continue
        samples = _count(conn, day)
        if done.get(day) == samples and day in hours_done:
            continue
        # 표본 수가 그대로인데 시간대만 없으면 시간대만 - 업데이트 뒤 90일치를 다시 GROUP BY 하지 않게.
        _roll(conn, day, samples, hours_only=done.get(day) == samples)
        rolled += 1
    return rolled


def prune(conn: sqlite3.Connection, cutoff_iso: str, source: Optional[str] = None) -> None:
    """`cutoff_iso` 의 날 **전** 묶음을 지운다 (그날은 일부만 지워졌고, 창은 그날을 원래 표에서
    읽는다). `source` 를 주면 그 출처의 줄만 - 표시는 남은 출처가 있으니 둔다. 커밋은 부르는 쪽."""

    day = _day(cutoff_iso)
    scope = " AND source = ?" if source else ""
    extra = (source,) if source else ()
    conn.execute("DELETE FROM server_daily_jobs WHERE day < ?" + scope, (day,) + extra)
    conn.execute("DELETE FROM server_daily_mounts WHERE day < ?" + scope, (day,) + extra)
    conn.execute("DELETE FROM server_daily_hours WHERE day < ?" + scope, (day,) + extra)
    if not source:
        conn.execute("DELETE FROM server_daily_done WHERE day < ?", (day,))


# ---------------------------------------------------------------------------
# 읽기 - 묶은 날 + 원래 표의 나머지
# ---------------------------------------------------------------------------

def _plan(conn, since: str, now: Optional[datetime],
          hours: bool = False) -> Tuple[List[str], List[Tuple[str, Optional[str]]]]:
    """(묶음에서 읽을 날들, 원래 표에서 읽을 [시작, 끝) 구간들). 끝이 None 이면 지금까지.

    `hours` 면 시간대 묶음이 **지금 규칙으로** 있는 날 (`HOURS_RULE`), 아니면 작업 · 마운트를 묶은 날."""

    today = _today(now)
    first = _day(since)
    table, rule = ("server_daily_hours", f" AND rule = {HOURS_RULE}") if hours else ("server_daily_done", "")
    done = {row[0] for row in conn.execute(
        f"SELECT DISTINCT day FROM {table} WHERE day > ? AND day < ?" + rule, (first, today))}
    rolled = sorted(done)
    spans: List[Tuple[str, Optional[str]]] = []
    start = since
    for day in rolled:
        if start < day:
            spans.append((start, day))
        start = _next(day)
    spans.append((max(start, since), None))
    return rolled, spans


def _where(span: Tuple[str, Optional[str]]) -> Tuple[str, list]:
    start, end = span
    if end is None:
        return "s.sampled_at >= ?", [start]
    return "s.sampled_at >= ? AND s.sampled_at < ?", [start, end]


def _merge(groups: Dict[tuple, dict], key: tuple, values: Iterable, fields) -> None:
    current = groups.get(key)
    if current is None:
        groups[key] = dict(zip(fields, values))
        return
    for name, value in zip(fields, values):
        if value is None:
            continue
        old = current.get(name)
        if old is None:
            current[name] = value
        elif name in _PEAKS:
            current[name] = max(old, value)
        else:
            current[name] = old + value


@dataclass
class Profile:
    """서버 부하 창의 '스캔 중 · 없음' (`split`) 과 '시간대별' (`hours`) - 표본을 다 읽어
    `loadreport.split_by_scan` · `hourly_profile` 로 셈한 것과 같은 답. `samples` 는 표본 수.

    `idle_hours` 는 스캔이 없던 표본만의 시간대별 - '가장 한가한 때' 는 여기서 고른다 (`loadreport.quietest_hours`). 주말
    이어 돌기면 이레 안에 모든 시간대에 스캔이 한 번은 돌아, 스캔이 전혀 없던 시간대를 찾으면 늘 비었다 (2026-12-30).

    `days` 는 날짜마다 따로 (2026-12-30 사용자 "최근 며칠을 고르면 시간대만 한 번 나옴 - 날짜 단위로 각각 보여야") -
    표본이 있는 첫날부터 오늘까지, 표본이 없던 날도 빈 채로 든다."""

    samples: int
    split: Dict[str, "loadreport.Bucket"]
    hours: List["loadreport.Bucket"]
    days: List["loadreport.DayLoad"] = field(default_factory=list)
    idle_hours: List["loadreport.Bucket"] = field(default_factory=list)


def _local_moment(day: str, hour: int, tz) -> Optional[datetime]:
    return None if hour < 0 else to_local(f"{day}T{hour:02d}:00:00+00:00", tz)


def _day_list(by_day: Dict[Tuple[date, int], "loadreport.HourLoad"], now: datetime) -> List["loadreport.DayLoad"]:
    """날짜 차례로, 빈 날도 채워. `now` 는 지역시간 - 지금 시간은 지난 만큼만 한 시간으로 친다."""

    if not by_day:
        return []
    current = by_day.get((now.date(), now.hour))
    if current is not None:
        current.whole = max(60.0, now.minute * 60.0 + now.second)
    first, last = min(day for day, _hour in by_day), max(max(day for day, _hour in by_day), now.date())
    days = [loadreport.DayLoad(first + timedelta(days=index)) for index in range((last - first).days + 1)]
    for (day, hour), load in by_day.items():
        days[(day - first).days].hours[hour] = load
    return days


def _sums_from(scanning: int, samples: int, scan_seconds: Optional[float], values: Sequence) -> "loadreport.Sums":
    sums = loadreport.Sums(samples=samples or 0, scan_samples=(samples or 0) if scanning else 0,
                           scan_seconds=scan_seconds or 0.0)
    for index, (name, _read, _only) in enumerate(loadreport.SUM_METRICS):
        total, count, peak = values[3 * index:3 * index + 3]
        if count:
            sums.add(name, total, count, peak)
    return sums


def profile(conn: sqlite3.Connection, since: str, now: Optional[datetime] = None,
            tz=None) -> Profile:
    """그 기간의 '스캔 중 · 없음' 과 지역시간 '시간대별' · '날짜별' - 묶은 날은 묶음에서, 오늘 · 범위 첫날
    (일부만) · 아직 안 묶은 날만 원래 표에서. `tz` 는 시험용 (평소에는 이 장비의 시간대)."""

    rolled, spans = _plan(conn, since, now, hours=True)
    with_scan, without = loadreport.Sums(), loadreport.Sums()
    by_day: Dict[Tuple[date, int], loadreport.HourLoad] = {}

    def put(day: str, hour: int, scanning: int, sums: "loadreport.Sums") -> None:
        (with_scan if scanning else without).merge(sums)
        local = _local_moment(day, hour, tz)
        if local is not None:
            load = by_day.setdefault((local.date(), local.hour), loadreport.HourLoad())
            (load.with_scan if scanning else load.without).merge(sums)

    if rolled:
        marks = ", ".join("?" for _ in rolled)
        sums_sql = ", ".join(f"MAX({name})" if name.endswith("_peak") else f"SUM({name})"
                             for name in _hour_fields())
        for row in conn.execute(
                "SELECT day, hour, scanning, SUM(samples), SUM(scan_seconds), " + sums_sql + " "
                "FROM server_daily_hours WHERE day IN (" + marks + ") "
                "GROUP BY day, hour, scanning", rolled):
            put(row[0], row[1], row[2], _sums_from(row[2], row[3], row[4], tuple(row)[5:]))
    for span in spans:
        where, params = _where(span)
        for (day, hour, _source, scanning), sums in _hour_sums(
                _hour_rows(conn, where, params), _heavy_runs(conn, *span)).items():
            put(day, hour, scanning, sums)
    days = _day_list(by_day, (now or datetime.now(timezone.utc)).astimezone(tz))
    by_hour: Dict[int, List[loadreport.HourLoad]] = {}
    for (_day_of, hour), load in sorted(by_day.items()):
        by_hour.setdefault(hour, []).append(load)
    idle = {hour: [loadreport.HourLoad(without=load.without, whole=load.whole) for load in loads if load.without.samples]
            for hour, loads in by_hour.items()}
    return Profile(
        samples=with_scan.samples + without.samples,
        split={"with_scan": with_scan.bucket(loadreport.WITH_SCAN_LABEL),
               "without_scan": without.bucket(loadreport.WITHOUT_SCAN_LABEL)},
        hours=[loadreport.mean_hour(by_hour[hour], loadreport.hour_label(hour)) for hour in sorted(by_hour)],
        days=days,
        idle_hours=[loadreport.mean_hour(idle[hour], loadreport.hour_label(hour)) for hour in sorted(idle) if idle[hour]],
    )


def _job_groups(conn, since: str, now: Optional[datetime]) -> Dict[tuple, dict]:
    rolled, spans = _plan(conn, since, now)
    groups: Dict[tuple, dict] = {}
    if rolled:
        marks = ", ".join("?" for _ in rolled)
        for row in conn.execute(
                "SELECT user_name, comm, is_ours, " + ", ".join(
                    f"MAX({f})" if f in _PEAKS else f"SUM({f})" for f in _JOB_FIELDS) + " "
                "FROM server_daily_jobs WHERE day IN (" + marks + ") "
                "GROUP BY user_name, comm, is_ours", rolled):
            _merge(groups, (row[0], row[1], row[2]), tuple(row)[3:], _JOB_FIELDS)
    for span in spans:
        where, params = _where(span)
        for row in conn.execute(
                "SELECT COALESCE(p.user_name, ''), p.comm, p.is_ours, " + _JOB_SUMS + " "
                "FROM server_sample_processes p JOIN server_samples s ON s.id = p.sample_id "
                "WHERE " + where + " GROUP BY COALESCE(p.user_name, ''), p.comm, p.is_ours",
                params):
            _merge(groups, (row[0], row[1], row[2]), tuple(row)[3:], _JOB_FIELDS)
    return groups


def jobs(conn: sqlite3.Connection, since: str, by: str = "cpu", limit: int = 20,
         now: Optional[datetime] = None) -> Tuple[List[dict], List[dict]]:
    """(그 기간에 서버를 쓴 작업 상위 `limit` 개, 그 가운데 우리 스캔 작업 상위 `limit` 개).

    줄은 `busiest_processes` 와 같은 칸 (`user_name, comm, is_ours, samples, cpu_avg, cpu_peak,
    rss_peak, cmdline`). 한 번 읽어 둘 다 낸다 - 예전에는 같은 표를 두 번 훑었다."""

    rows = []
    for (user, comm, ours), group in _job_groups(conn, since, now).items():
        count = group.get("cpu_n") or 0
        rows.append({
            "user_name": user or None, "comm": comm, "is_ours": int(ours or 0),
            "samples": group.get("samples") or 0,
            "cpu_avg": (group["cpu_sum"] / count) if count and group.get("cpu_sum") is not None else None,
            "cpu_peak": group.get("cpu_peak"), "rss_peak": group.get("rss_peak"),
            "cmdline": group.get("cmdline"),
        })
    if by == "mem":
        rows.sort(key=lambda row: -(row["rss_peak"] or 0))
    else:
        rows.sort(key=lambda row: -(row["cpu_peak"] or 0))
    return rows[:limit], [row for row in rows if row["is_ours"]][:limit]


def _norm(path: str) -> str:
    return posixpath.normpath(str(path).replace("\\", "/"))


def _ancestors(path: str) -> List[str]:
    """`/a/b/c` -> `/a/b/c`, `/a/b`, `/a`, `/` - 계정을 품을 수 있는 마운트 지점 후보."""

    path = _norm(path)
    out = [path]
    while True:
        parent = posixpath.dirname(path)
        if not parent or parent == path:
            return out
        out.append(parent)
        path = parent


def _holds(outer: str, inner: str) -> bool:
    return inner == outer or inner.startswith(outer.rstrip("/") + "/")


def account_mounts(found: Iterable[str], accounts: Sequence[str], nested: Iterable[str] = ()) -> Set[str]:
    """찾은 마운트 지점 가운데 계정 몫 - 계정마다 품은 가장 깊은 것, 그리고 계정 아래에 걸린 것.

    `/proj` 와 `/proj/abc` 가 둘 다 NFS 로 걸려 있으면 `/proj/abc/u1` 계정은 `/proj/abc` 만이다."""

    found = set(found)
    targets = [_norm(path) for path in accounts]
    keep = {point for point in found if point in set(nested)
            or any(point != target and _holds(target, point) for target in targets)}
    for target in targets:
        holders = [point for point in found if _holds(point, target)]
        if holders:
            keep.add(max(holders, key=len))
    return keep


def mounts(conn: sqlite3.Connection, since: str, now: Optional[datetime] = None,
           accounts: Optional[Sequence[str]] = None, nested: Iterable[str] = ()) -> List[dict]:
    """마운트별 요약 - `mount_activity` 와 같은 칸, 오간 양이 큰 것부터.

    `accounts` (계정 경로 - 심링크는 풀어서) 를 주면 **그 계정이 올라탄 마운트만** 읽는다 (2026-12-10
    사용자 "nfs 전 계정 마운트를 체크할 필요가 있나 - 53초 중 48초가 마운트"). 계정 경로의 조상들과
    `nested` (계정 아래에 걸린 마운트, `paths.account_mount_points`) 만 `IN` 으로 고르므로 표본마다
    기본 키로 몇 줄만 찾아 읽는다 - 남의 automount 수백 줄을 GROUP BY 로 훑지 않는다."""

    names: Optional[List[str]] = None
    if accounts is not None:
        nested = sorted({_norm(point) for point in nested})
        names = sorted({point for path in accounts for point in _ancestors(path)} | set(nested))
        if not names:
            return []
    rolled, spans = _plan(conn, since, now)
    groups: Dict[tuple, dict] = {}
    pick, pick_params = "", []
    if names is not None:
        pick_params = list(names)
    if rolled:
        marks = ", ".join("?" for _ in rolled)
        if names is not None:
            pick = " AND mount_point IN (" + ", ".join("?" for _ in names) + ")"
        for row in conn.execute(
                "SELECT mount_point, device, " + ", ".join(
                    f"MAX({f})" if f in _PEAKS else f"SUM({f})" for f in _MOUNT_FIELDS) + " "
                "FROM server_daily_mounts WHERE day IN (" + marks + ")" + pick + " "
                "GROUP BY mount_point, device", rolled + pick_params):
            _merge(groups, (row[0], row[1]), tuple(row)[2:], _MOUNT_FIELDS)
    if names is not None:
        pick = " AND m.mount_point IN (" + ", ".join("?" for _ in names) + ")"
    for span in spans:
        where, params = _where(span)
        for row in conn.execute(
                "SELECT m.mount_point, COALESCE(m.device, ''), " + _MOUNT_SUMS + " "
                "FROM server_samples s JOIN server_sample_mounts m ON m.sample_id = s.id "
                "WHERE " + where + pick + " GROUP BY m.mount_point, COALESCE(m.device, '')",
                params + pick_params):
            _merge(groups, (row[0], row[1]), tuple(row)[2:], _MOUNT_FIELDS)
    if names is not None:
        keep = account_mounts({mount for mount, _device in groups}, list(accounts), nested)
        groups = {key: group for key, group in groups.items() if key[0] in keep}

    def average(group, total, count):
        n = group.get(count) or 0
        return (group[total] / n) if n and group.get(total) is not None else None

    rows = [{
        "mount_point": mount, "device": device or None,
        "samples": group.get("samples") or 0, "total_ops": group.get("total_ops"),
        "ops_avg": average(group, "ops_sum", "ops_n"), "ops_peak": group.get("ops_peak"),
        "read_bytes": group.get("read_bytes"),
        "rtt_avg": average(group, "rtt_sum", "rtt_n"), "rtt_peak": group.get("rtt_peak"),
        "queue_avg": average(group, "queue_sum", "queue_n"),
        "queue_share_peak": group.get("queue_share_peak"),
    } for (mount, device), group in groups.items()]
    rows.sort(key=lambda row: -(row["total_ops"] or 0))
    return rows
