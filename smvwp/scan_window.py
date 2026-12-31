"""22:00~06:00 야간 실행 시간창 계산.

DESIGN.md 2부 9절의 열린 질문 - "기존 22:00~06:00 시간창 정책을 그대로
가져올지" - 에 대한 결정: 원칙(야간에만 무거운 상세 스캔, 06:00에는 강제
종료가 아니라 체크포인트를 남기고 안전하게 멈춤)을 그대로 계승하되 코드는
새로 짠다. 시간은 서버의 로컬 벽시계 기준이다 (cron도 로컬 시간으로 도니까).

터미널에서 사람이 직접 실행하는 스캔은 이 시간창의 적용을 받지 않는다
(DESIGN.md 1부 3절 "의도적 진단/복구 경로") - 호출자가 `bypass=True`로 넘기면
된다. 이 모듈 자체는 그 판단을 하지 않고, 창 여부와 남은 시간만 계산해 준다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import FrozenSet, Optional, Tuple

from . import i18n

DEFAULT_START_HOUR = 22
DEFAULT_END_HOUR = 6

# 금요일(4). 주말 이어 돌기의 시간창은 금요일 start_hour 에 열려 월요일 end_hour 에 닫힌다.
FRIDAY = 4

# 토(5), 일(6). `datetime.weekday()` 기준.
WEEKEND_WEEKDAYS = (5, 6)

ONE_DAY = timedelta(days=1)

# 쉬는 날이 이어진 줄을 찾을 때 한쪽으로 보는 날 수의 한도 (어떤 설정이어도 끝이 있게).
MAX_RUN_DAYS = 400


@dataclass(frozen=True)
class DaysOff:
    """밤낮 없이 이어 도는 쉬는 날 - 토·일(`weekend`)과 고른 공휴일(`holidays`).

    시간창 함수들의 `weekend` 자리에 그대로 넘긴다. 쉬는 날이 하나도 없으면 거짓이다.
    예전처럼 참/거짓을 넘겨도 된다 (참이면 토·일만)."""

    weekend: bool = True
    holidays: FrozenSet[date] = frozenset()

    def __bool__(self) -> bool:
        return self.weekend or bool(self.holidays)

    def is_off(self, day: date) -> bool:
        return (self.weekend and day.weekday() in WEEKEND_WEEKDAYS) or day in self.holidays


WEEKEND_ONLY = DaysOff()


def parse_holidays(values) -> FrozenSet[date]:
    """설정의 공휴일 목록(`YYYY-MM-DD` 글)을 날짜로. 못 읽는 것은 뺀다 (설정을 읽을 때 이미
    거르므로 여기 오는 것은 손으로 만든 설정뿐이다)."""

    if not isinstance(values, (list, tuple, set, frozenset)):
        return frozenset()
    days = set()
    for value in values:
        try:
            days.add(date.fromisoformat(str(value).strip()))
        except ValueError:
            continue
    return frozenset(days)


def weekend_through(settings) -> DaysOff:
    """설정의 이어 도는 쉬는 날 - 주말 이어 돌기(`detail_scan_weekend_through`)와 고른 공휴일
    (`detail_scan_holidays`, 2026-12-06 사용자 결정), 법정공휴일 (`detail_scan_legal_holidays`,
    2026-12-16). 설정 값이 없는 옛 것·흉내 낸 것은 없음."""

    holidays = parse_holidays(getattr(settings, "detail_scan_holidays", ()))
    if getattr(settings, "detail_scan_legal_holidays", False) is True:
        from . import legal_holidays

        holidays = holidays | legal_holidays.days()
    return DaysOff(
        weekend=bool(getattr(settings, "detail_scan_weekend_through", False)),
        holidays=holidays,
    )


def weekend_at(now: datetime, start_hour: int = DEFAULT_START_HOUR, days_off=True) -> bool:
    """이 시각을 '주말' (주말 · 공휴일 세기 · 표기) 로 보나 - **그날이 쉬는 날**이거나, 시간창이 열린 뒤
    (`start_hour` 부터) 이고 **다음 날이 쉬는 날**.

    2026-12-16 사용자 "주말은 밤낮없이 주말로 표기". 예전에는 '끝나는 아침이 쉬는 날인가' 만 봐서
    (`ends_on_weekend`), 토 · 일 낮에 이어 도는 스캔이 평일 밤으로, 일요일 밤이 평일로 나왔다. 이제 금요일
    22시부터 일요일 24시까지가 주말이고, 월요일 0~6시만 평일 밤이다 (공휴일도 같다)."""

    off = _days_off(days_off)
    if off is None:
        return False
    today = now.date()
    return off.is_off(today) or (now.hour >= start_hour and off.is_off(today + ONE_DAY))


def calendar_days_off(settings) -> DaysOff:
    """달력의 쉬는 날 - 토 · 일은 늘 (주말 이어 돌기를 꺼도 토요일은 주말이다), 고른 공휴일 · 법정공휴일."""

    return DaysOff(weekend=True, holidays=weekend_through(settings).holidays)


def _days_off(weekend) -> Optional[DaysOff]:
    """`weekend` 자리의 값 - `DaysOff`, 또는 예전처럼 참/거짓 (참이면 토·일만). 없으면 None."""

    if isinstance(weekend, DaysOff):
        return weekend if weekend else None
    return WEEKEND_ONLY if weekend else None


def _at(day: date, hour: int) -> datetime:
    return datetime.combine(day, datetime.min.time()).replace(hour=hour)


def _run_around(seed: date, off: DaysOff, start_hour: int, end_hour: int) -> Tuple[date, date]:
    """`seed` 가 든 쉬는 날 줄의 `(첫날, 끝날)`.

    일하는 날 하루를 사이에 둔 두 줄은 시간창이 겹치면(start_hour < end_hour, 예: 01~06시)
    한 줄로 친다. 22~06시면 그 하루 낮(06~22시)이 둘을 가른다."""

    bridge = start_hour < end_hour
    first = last = seed
    for _ in range(MAX_RUN_DAYS):
        if off.is_off(first - ONE_DAY):
            first -= ONE_DAY
        elif bridge and off.is_off(first - 2 * ONE_DAY):
            first -= 2 * ONE_DAY
        else:
            break
    for _ in range(MAX_RUN_DAYS):
        if off.is_off(last + ONE_DAY):
            last += ONE_DAY
        elif bridge and off.is_off(last + 2 * ONE_DAY):
            last += 2 * ONE_DAY
        else:
            break
    return first, last


def weekend_block(now: datetime, start_hour: int = DEFAULT_START_HOUR,
                  end_hour: int = DEFAULT_END_HOUR, days_off=True):
    """`now` 가 든 쉬는 날 시간창 `(열림, 닫힘)`. 든 것이 아니면 None.

    쉬는 날(토·일, 고른 공휴일 - `days_off`)이 이어진 줄의 **전날 start_hour 부터 다음 날
    end_hour 까지**. 토·일이면 금요일 밤부터 월요일 아침까지, 수요일이 공휴일이면 화요일
    밤부터 목요일 아침까지, 월요일이 공휴일이면 금요일 밤부터 화요일 아침까지 한 덩어리.

    쉬는 날에는 사람이 거의 없어 밤과 낮을 가를 까닭이 없다. 큰 계정은 한 밤에 못 끝나
    밤마다 06시에 멈췄다 22시에 다시 잇는데, 주말 이틀 낮을 그냥 놀렸다. 그 덩어리
    전체를 **한 밤** 으로 본다 (이름도 하나 - 같은 계정을 한 덩어리에 두 번 재지 않는다)."""

    off = _days_off(days_off)
    if off is None:
        return None
    today = now.date()
    if off.is_off(today):
        seed = today
    elif now.hour >= start_hour and off.is_off(today + ONE_DAY):
        seed = today + ONE_DAY
    elif now.hour < end_hour and off.is_off(today - ONE_DAY):
        seed = today - ONE_DAY
    else:
        return None
    first, last = _run_around(seed, off, start_hour, end_hour)
    opens = _at(first - ONE_DAY, start_hour)
    closes = _at(last + ONE_DAY, end_hour)
    if opens <= now < closes:
        return opens, closes
    return None


def is_within_window(now: datetime, start_hour: int = DEFAULT_START_HOUR, end_hour: int = DEFAULT_END_HOUR,
                     weekend: bool = False) -> bool:
    """`now`가 [start_hour, end_hour) 야간 시간창 안에 있는지 (자정을 넘어가는
    경우도 처리). `weekend` 면 쉬는 날 덩어리 안도 (`weekend_block`)."""

    if weekend_block(now, start_hour, end_hour, weekend) is not None:
        return True
    hour = now.hour
    if start_hour == end_hour:
        return True  # 24시간 창 (설정 실수 방지용 안전한 기본 동작)
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


def night_key(
    now: datetime, start_hour: int = DEFAULT_START_HOUR, end_hour: int = DEFAULT_END_HOUR,
    weekend: bool = False,
) -> Optional[str]:
    """이 시각이 속한 밤의 이름. 시간창 밖이면 None.

    **끝나는 아침의 날짜**를 이름으로 쓴다. 22시와 그다음 01시는 날짜가 다르지만
    같은 밤이므로, 시작 날짜로 이름을 지으면 자정에 밤이 두 개로 갈라진다.
    """

    block = weekend_block(now, start_hour, end_hour, weekend)
    if block is not None:
        return block[1].strftime("%Y-%m-%d")
    if not is_within_window(now, start_hour, end_hour):
        return None
    morning = now if now.hour < end_hour else now + timedelta(days=1)
    return morning.strftime("%Y-%m-%d")


def cycle_key(
    now: datetime, start_hour: int = DEFAULT_START_HOUR, end_hour: int = DEFAULT_END_HOUR,
    weekend: bool = False,
) -> str:
    """이 시각이 속한 **하루**(밤이 열리는 때부터 다음 밤이 열리기 전까지)의 이름.

    밤 안이면 그 밤의 이름(`night_key`), 낮이면 오늘 아침 끝난 밤의 이름 - 낮 실행은 그 밤이
    못 끝낸 것을 잇는다. 한 계정은 한 하루에 한 번만 잰다 (`nightly_scan._skip_done_tonight`)
    - 같은 하루에 두 번 재면 '지난 스캔 대비' 가 몇 시간 전 대비가 된다."""

    key = night_key(now, start_hour, end_hour, weekend)
    return key if key is not None else now.strftime("%Y-%m-%d")


def cycle_of(moment: datetime, settings) -> str:
    """`cycle_key` 를 설정의 시간창으로."""

    return cycle_key(moment, int(getattr(settings, "detail_scan_window_start_hour", DEFAULT_START_HOUR)),
                     int(getattr(settings, "detail_scan_window_end_hour", DEFAULT_END_HOUR)), weekend_through(settings))


def window_opened_at(
    now: datetime, start_hour: int = DEFAULT_START_HOUR, end_hour: int = DEFAULT_END_HOUR,
    weekend: bool = False,
) -> Optional[datetime]:
    """지금 열려 있는 시간창이 열린 시각. 창 밖이면 None."""

    block = weekend_block(now, start_hour, end_hour, weekend)
    if block is not None:
        return block[0]
    if not is_within_window(now, start_hour, end_hour):
        return None
    opened = now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    if opened > now:
        opened -= timedelta(days=1)
    return opened


def local_time_of(stamp) -> Optional[datetime]:
    """DB 에 남은 ISO 시각(대개 UTC)을 이 장비의 현지 시각으로. 못 읽으면 None.

    시간창과 밤의 이름은 현지 시각으로 따지는데, 실행 기록은 UTC 로 남는다."""

    try:
        value = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    if value.tzinfo is not None:
        value = value.astimezone().replace(tzinfo=None)
    return value


def next_window_end(now: datetime, end_hour: int = DEFAULT_END_HOUR, weekend: bool = False,
                    start_hour: int = DEFAULT_START_HOUR) -> datetime:
    """지금 진행 중이거나 다음에 올 시간창이 끝나는 시각(그날의 end_hour:00).

    `now`가 이미 자정을 넘어 창 뒤쪽(예: 02:00)에 있으면 오늘의 end_hour가
    경계이고, 그렇지 않으면(자정 전이거나 주간) 내일의 end_hour가 경계다.
    """

    block = weekend_block(now, start_hour, end_hour, weekend)
    if block is not None:
        return block[1]
    end_today = now.replace(hour=end_hour, minute=0, second=0, microsecond=0)
    if now.hour < end_hour:
        return end_today
    return end_today + timedelta(days=1)


def ends_on_weekend(now: datetime, end_hour: int = DEFAULT_END_HOUR, weekend: bool = False,
                    start_hour: int = DEFAULT_START_HOUR, holidays=()) -> bool:
    """이 스캔이 **끝나는 아침**이 주말(이나 고른 공휴일 - `holidays`) 아침인가.

    ## 왜 "지금 무슨 요일인가"를 묻지 않는가

    야간 스캔은 자정을 넘어간다. 그래서 "오늘이 주말인가"는 틀린 질문이고,
    맞는 질문은 **"내일 아침에 누가 출근하는가"**다. 스캔이 만든 부하는 밤새
    쌓였다가 그 아침에 자리에 앉는 사람에게 청구되기 때문이다.

    두 밤이 정반대가 된다:

    - **금요일 22:00** 시작 -> 토요일 06:00 종료. 토요일 아침은 한산하다.
      **주말 밤이다.**
    - **일요일 22:00** 시작 -> 월요일 06:00 종료. 월요일 아침에 전원이
      출근한다. **평일 밤이다.**

    "오늘이 주말인가"로 판정하면 이 둘이 정확히 뒤집힌다 - 가장 한산한 금요일
    밤을 얌전히 돌고, 가장 붐비는 월요일 아침 직전에 세게 돌게 된다.

    `next_window_end`를 그대로 재사용하므로, 판정 기준이 **스캔이 실제로 멈추는
    시각**과 언제나 일치한다 (두 곳에 같은 계산을 따로 두면 어긋난다).

    주말 이어 돌기(`weekend`)의 덩어리 안에서는 마지막 밤(일요일 start_hour 부터)만
    평일 밤이고 그 앞은 주말이다 - 덩어리의 끝(월요일)만 보면 금요일 밤까지 평일이 된다.
    공휴일 덩어리도 같다 (수요일 공휴일이면 수요일 밤만 평일 밤).
    """

    block = weekend_block(now, start_hour, end_hour, weekend)
    if block is not None:
        last_night = block[1].replace(hour=start_hour) - timedelta(days=1)
        return now < last_night
    morning = next_window_end(now, end_hour)
    return morning.weekday() in WEEKEND_WEEKDAYS or morning.date() in set(holidays or ())


def seconds_remaining(now: datetime, end_hour: int = DEFAULT_END_HOUR, weekend: bool = False,
                      start_hour: int = DEFAULT_START_HOUR) -> float:
    """시간창이 끝날 때까지 남은 초. 이미 지났으면 0."""

    remaining = (next_window_end(now, end_hour, weekend, start_hour) - now).total_seconds()
    return max(0.0, remaining)


def describe(now: datetime, start_hour: int = DEFAULT_START_HOUR, end_hour: int = DEFAULT_END_HOUR,
             weekend: bool = False) -> str:
    """진단/GUI 표시용 사람이 읽는 상태 문자열 (현재 언어로)."""

    if is_within_window(now, start_hour, end_hour, weekend):
        minutes = seconds_remaining(now, end_hour, weekend, start_hour) / 60
        if minutes >= 600:
            # 주말 덩어리는 이틀 넘게 열려 있다 - '약 3000분' 은 읽히지 않는다.
            return i18n.t("scan.window_open_hours", hours=f"{minutes / 60:.0f}")
        return i18n.t("scan.window_open", minutes=f"{minutes:.0f}")
    return i18n.t("scan.window_closed", start=start_hour, end=end_hour)
