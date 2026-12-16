"""대한민국 법정공휴일 (관공서의 공휴일에 관한 규정) - 주말처럼 밤낮없이 이어 돈다 (2026-12-16).

사용자: "주말에 법정공휴일도 넣어 줘야 할 것 같고". 예전에는 공휴일을 계정관리 설정 '스캔 일정' 에서 하루씩
골라야 했다 (`detail_scan_holidays`). 폐쇄망이라 달력 서비스를 못 부르므로 표를 코드에 둔다 - 음력 날(설날 ·
부처님오신날 · 추석)과 대체공휴일 · 선거일은 해마다 다르다.

- 표에 든 해: 2026 · 2027 (`YEARS`). 그 밖의 해는 양력 고정일만 (`FIXED`) - 음력 날 · 대체공휴일은 빠진다.
  `covered(year)` 가 거짓이면 진단이 표를 늘리라고 알린다.
- 노동절(5/1) · 제헌절(7/17) 은 2026년부터 공휴일 (공휴일에 관한 법률 개정 · 2026-04-28 국무회의 의결).
- 현충일(6/6) 은 대체공휴일이 없다. 설날 · 추석 연휴는 일요일 · 다른 공휴일과 겹칠 때만 (토요일은 아님).
- 임시공휴일은 그때그때 정해지므로 표에 없다 - 설정 '공휴일에도 쭉 스캔' 에서 골라 더한다.

설정 `detail_scan_legal_holidays` (기본 켬) 를 끄면 쓰지 않는다 (`scan_window.weekend_through`).
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Dict, FrozenSet, Iterable, Optional, Tuple

# (월, 일, 이름) - 해마다 같은 날
FIXED: Tuple[Tuple[int, int, str], ...] = (
    (1, 1, "신정"),
    (3, 1, "삼일절"),
    (5, 1, "노동절"),
    (5, 5, "어린이날"),
    (6, 6, "현충일"),
    (7, 17, "제헌절"),
    (8, 15, "광복절"),
    (10, 3, "개천절"),
    (10, 9, "한글날"),
    (12, 25, "성탄절"),
)
# 노동절 · 제헌절이 공휴일이 된 해
FROM_2026 = {"노동절", "제헌절"}

# 해마다 다른 날 - 음력 날 · 대체공휴일 · 선거일 (우주항공청 월력요항 기준)
MOVING: Dict[int, Tuple[Tuple[str, str], ...]] = {
    2026: (
        ("2026-02-16", "설날 연휴"), ("2026-02-17", "설날"), ("2026-02-18", "설날 연휴"),
        ("2026-03-02", "대체공휴일 (삼일절)"),
        ("2026-05-24", "부처님오신날"), ("2026-05-25", "대체공휴일 (부처님오신날)"),
        ("2026-06-03", "전국동시지방선거"),
        ("2026-08-17", "대체공휴일 (광복절)"),
        ("2026-09-24", "추석 연휴"), ("2026-09-25", "추석"), ("2026-09-26", "추석 연휴"),
        ("2026-10-05", "대체공휴일 (개천절)"),
    ),
    2027: (
        ("2027-02-06", "설날 연휴"), ("2027-02-07", "설날"), ("2027-02-08", "설날 연휴"),
        ("2027-02-09", "대체공휴일 (설날)"),
        ("2027-05-03", "대체공휴일 (노동절)"),
        ("2027-05-13", "부처님오신날"),
        ("2027-07-19", "대체공휴일 (제헌절)"),
        ("2027-08-16", "대체공휴일 (광복절)"),
        ("2027-09-14", "추석 연휴"), ("2027-09-15", "추석"), ("2027-09-16", "추석 연휴"),
        ("2027-10-04", "대체공휴일 (개천절)"),
        ("2027-10-11", "대체공휴일 (한글날)"),
        ("2027-12-27", "대체공휴일 (성탄절)"),
    ),
}
YEARS = tuple(sorted(MOVING))


def covered(year: int) -> bool:
    """그 해의 음력 날 · 대체공휴일까지 표에 있나."""

    return year in MOVING


def of_year(year: int) -> Dict[date, str]:
    """그 해의 법정공휴일 `{날: 이름}` - 표에 없는 해는 양력 고정일만."""

    days: Dict[date, str] = {}
    for month, day, name in FIXED:
        if name in FROM_2026 and year < 2026:
            continue
        days[date(year, month, day)] = name
    for text, name in MOVING.get(year, ()):
        days[date.fromisoformat(text)] = name
    return days


def days(years: Optional[Iterable[int]] = None) -> FrozenSet[date]:
    """법정공휴일 날들 - 기본은 표의 첫해부터 열다섯 해 (표 밖의 해는 양력 고정일만)."""

    if years is None:
        return _default_days()
    wanted = set(years)
    found = set()
    for year in wanted:
        found.update(of_year(year))
    return frozenset(found)


@lru_cache(maxsize=1)
def _default_days() -> FrozenSet[date]:
    # 상태를 읽을 때마다 부른다 (`scan_window.weekend_through`) - 한 번만 만든다
    return days(range(YEARS[0], YEARS[-1] + 15))


def name_of(day: date) -> Optional[str]:
    return of_year(day.year).get(day)
