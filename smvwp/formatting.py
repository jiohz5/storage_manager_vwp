"""숫자와 상태를 사람이 읽는 문자열로 바꾼다 (Qt 없음).

## 왜 GUI 밖에 있는가

예전에는 `gui/widgets.py` 안에서 Qt 위젯들과 섞여 있었다. 그러면 이 함수들을
시험하려고 해도 **PyQt5 를 임포트해야** 하는데, 개발 PC 에는 없다. 서식은
어긋나기 쉬운 곳인데(단위, 반올림, 빈 값 표기) 정작 시험이 하나도 없었다.

Qt 를 쓰지 않는 코드가 Qt 파일 안에 있으면 그 코드는 영원히 시험 밖에 남는다.
`gui/widgets.py` 는 이제 여기서 가져다 쓰고, 자기는 그리는 일만 한다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from . import i18n, tiers


def unavailable_text(reason: str, detail: str, when: str, account: str) -> str:
    """계정 경로를 못 봐 그 밤을 건너뛴 것을 한 문장으로.

    요약 화면과 일간 보고서가 같이 쓴다. 까닭은 코드로 남아 있다
    (`nightly_scan.UNAVAILABLE_*`) - 여기서 화면 언어로 말한다."""

    key = "digest.item.unavailable_empty" if reason == "empty" else "digest.item.unavailable_unreadable"
    return i18n.t(
        key,
        account=account,
        when=local_minute_text(when),
        detail=detail or i18n.t("common.unknown_value"),
    )


# ---------------------------------------------------------------------------
# 시각 - 저장은 UTC, 표시는 지역시간
# ---------------------------------------------------------------------------
#
# 모든 시각은 UTC로 저장한다(`scan_store.utc_now_iso`). 그래야 서머타임이나
# 서버 시간대 변경에 흔들리지 않고, 구간 계산이 언제나 옳다.
#
# 그런데 **화면과 보고서는 그것을 그대로 잘라 쓰고 있었다.** 한국시간은
# UTC+9 라, 오전 9시에 돌린 스캔이 `00:00` 으로 나왔다. 밤 0시~9시 사이에
# 일어난 일은 **날짜까지 하루 전으로** 나왔는데, 이 도구의 말투가 온통
# "260819 스캔"과 밤 시간창이라 특히 나쁘다.
#
# 문자열을 자르는 방식은 이 오류를 눈에 안 띄게 만든다 - `[:19]` 는 어떤
# ISO 문자열이든 그럴듯한 결과를 내놓기 때문이다. 그래서 자르지 않고 반드시
# 여기를 거치게 한다.


def to_local(iso_text, tz=None) -> Optional[datetime]:
    """저장된 ISO 문자열을 지역시간 `datetime` 으로. 못 읽으면 None.

    시간대 정보가 없는 값은 UTC로 본다 - 이 프로그램이 쓰는 모든 시각이
    UTC이고, 지역시간으로 잘못 보면 9시간이 더 밀린다.

    `tz` 를 주면 그 시간대로 바꾼다. 평소에는 쓰지 않지만(장비의 시간대를
    따르는 것이 맞다) **시험이 개발 PC 의 시간대에 기대지 않게** 하려면
    필요하다. 이 이음매가 없으면 정작 문제가 났던 한국시간 경우가 반입
    장비에서만 돌고 개발 PC 에서는 건너뛰어진다."""

    if not iso_text:
        return None
    try:
        parsed = datetime.fromisoformat(str(iso_text))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(tz)
    except (OSError, ValueError):  # pragma: no cover - 시간대 설정이 깨진 장비
        return parsed


def relative_path(path, root, root_label: str = ".") -> str:
    """계정 폴더 아래 경로를 **계정 기준**으로 줄인다.

    한 계정의 표에서는 모든 행이 같은 `/ifs/proj/design/<계정>/` 으로 시작한다.
    그 앞머리가 칸 폭을 다 먹어서 정작 다른 부분(뒤쪽)이 `...` 으로 잘렸다.
    앞머리는 표 위 설명에 한 번만 적고, 칸에는 달라지는 부분만 둔다.

    계정 밖의 경로는 그대로 둔다 - 줄였다가 다른 곳으로 읽히면 안 된다.
    `/ifs/a` 계정에서 `/ifs/ab/x` 가 `b/x` 로 줄면 거짓말이므로 경계는 `/` 로
    가른다."""

    text = "" if path is None else str(path)
    base = "" if root is None else str(root).rstrip("/")
    if not text or not base:
        return text
    if text.rstrip("/") == base:
        return root_label
    if text.startswith(base + "/"):
        return text[len(base) + 1:]
    return text


def local_datetime_text(iso_text, fallback: str = "-", tz=None) -> str:
    """`2026-09-10 09:00:00` (지역시간)."""

    moment = to_local(iso_text, tz)
    return moment.strftime("%Y-%m-%d %H:%M:%S") if moment else fallback


def local_minute_text(iso_text, fallback: str = "-", tz=None) -> str:
    """`2026-09-10 09:00` - 초까지 볼 이유가 없는 곳에서."""

    moment = to_local(iso_text, tz)
    return moment.strftime("%Y-%m-%d %H:%M") if moment else fallback


def local_date_text(iso_text, fallback: str = "-", tz=None) -> str:
    """`2026-09-10` (지역시간 기준 날짜).

    UTC 날짜를 그대로 쓰면 새벽 0~9시에 일어난 일이 전날로 적힌다."""

    moment = to_local(iso_text, tz)
    return moment.strftime("%Y-%m-%d") if moment else fallback


def day_text(day) -> str:
    """`12/03(목)` (영어 `Thu 12/03`) - 날짜 목록처럼 무슨 요일인지가 같이 읽혀야 하는 곳에서."""

    weekdays = i18n.t("time.weekdays").split(",")
    return i18n.t("time.day", md=day.strftime("%m/%d"), weekday=weekdays[day.weekday()])


def local_day_minute_text(iso_text, fallback: str = "-", tz=None) -> str:
    """`12/03(목) 06:00` - 이 장비 시각. 보고서 띠처럼 '언제 것' 을 한눈에 볼 곳에서.

    ISO·UTC 를 그대로 보이면 (`2026-12-02T21:00:00+00:00`) 한국 아침 6시 보고서가 전날 밤
    9시로 읽힌다 (시안 v2 점검 8)."""

    moment = to_local(iso_text, tz)
    if moment is None:
        return fallback
    return i18n.t("time.day_minute", day=day_text(moment.date()), time=moment.strftime("%H:%M"))


def tier_badge_text(tier: str, pct: Optional[float]) -> str:
    return tiers.display_text(tier, pct)


def format_kb(size_kb: Optional[int]) -> str:
    """KB 정수를 사람이 읽는 크기 문자열로. 값이 없으면 '-'.

    `du -sk`가 KB 단위로 주므로 KB를 기준 단위로 삼는다. 1024 배수를 쓰되
    소수점 한 자리까지만 보여준다 (정밀도를 실제보다 높아 보이게 하지 않기
    위해 유효숫자를 늘리지 않는다)."""

    if size_kb is None:
        return "-"
    value = float(size_kb)
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        if abs(value) < 1024 or unit == "PB":
            if unit == "KB":
                return f"{int(value):,} KB"
            return f"{value:,.1f} {unit}"
        value /= 1024
    return f"{value:,.1f} PB"  # pragma: no cover - 위 루프에서 반환됨




def format_count(count) -> str:
    """개수를 눈으로 견줄 만큼만 - `8,200` · `1,830만` · `1.2억` (영어 `18.3M`). 모르면 '-'.

    단위는 언어마다 다르다 (`count.units` - `이름=크기` 를 큰 것부터)."""

    if count is None:
        return "-"
    value = int(count)
    for item in i18n.t("count.units").split(","):
        unit, _sep, size = item.partition("=")
        if value >= int(size):
            scaled = value / int(size)
            return f"{scaled:,.1f}{unit}" if scaled < 10 else f"{scaled:,.0f}{unit}"
    return f"{value:,}"


def length_text(seconds: float) -> str:
    """걸린 시간 - `8시간` · `1시간 20분` · `40분` · `1분 미만`. 이틀이 넘어도 시간으로."""

    minutes = int(round(max(0.0, seconds) / 60.0))
    if minutes < 1:
        return i18n.t("history.span.moment")
    hours, rest = divmod(minutes, 60)
    if not hours:
        return i18n.t("history.span.minutes", minutes=rest)
    return i18n.t("history.span.hours", hours=hours) if not rest else i18n.t(
        "history.span.both", hours=hours, minutes=rest)


def scan_label(completed_at, fallback_generation=None, tz=None) -> str:
    """스캔을 가리키는 이름. 완료 시각이 있으면 **날짜**로, 없으면 회차 번호로.

    "3번째 스캔"은 내부 번호라 사용자에게 기준점이 못 된다. "260819 스캔"은
    그날 무슨 일이 있었는지와 바로 연결된다 - 사람이 실제로 기억하는 단위다.

    한국어는 사내 관례대로 `YYMMDD`, 영어는 오해가 없도록 `YYYY-MM-DD`를 쓴다.
    """

    moment = to_local(completed_at, tz)
    if moment is not None:
        # 지역시간으로 바꾼 뒤 날짜를 뗀다. UTC 날짜를 그대로 쓰면 새벽에 끝난
        # 스캔이 전날 것으로 불린다 - 이름이 하루 어긋나면 사람은 그 스캔을
        # 아예 다른 날 것으로 기억한다.
        if i18n.get_language() == i18n.KOREAN:
            return moment.strftime("%y%m%d")
        return moment.strftime("%Y-%m-%d")
    if fallback_generation is not None:
        return i18n.t("scan.nth", n=fallback_generation)
    return i18n.t("common.none")


def format_size_pair(used_kb: Optional[int], total_kb: Optional[int]) -> str:
    """`17.2 / 40.0 TB` 처럼 사용량과 총 용량을 한 칸에 보여준다.

    **두 값에 같은 단위를 쓴다.** 각자 알아서 단위를 고르게 하면
    `950.0 GB / 1.0 TB`처럼 나와서, 한눈에 비교하라고 붙여 놓은 표시가 오히려
    암산을 요구하게 된다. 큰 쪽(총 용량)의 단위로 맞춘다.

    **단위는 TB에서 멈춘다.** 실제 계정은 많아야 수십 TB라 PB로 올라가면
    `0.0 / 0.0 PB`처럼 뭉개져 아무것도 못 읽는다. 100TB대까지는 TB로 두는 편이
    훨씬 잘 읽힌다 (`99.1 / 100.0 TB`).
    """

    if total_kb is None:
        return format_kb(used_kb) if used_kb is not None else "-"

    unit, divisor = _unit_for(total_kb, max_unit="TB")
    used_text = f"{used_kb / divisor:,.1f}" if used_kb is not None else "?"
    return f"{used_text} / {total_kb / divisor:,.1f} {unit}"


_UNITS = ("KB", "MB", "GB", "TB", "PB")


def _unit_for(size_kb: int, max_unit: str = "PB") -> "tuple":
    """이 크기를 읽기 좋은 단위와 그 나눗수. `max_unit`에서 올라가기를 멈춘다."""

    limit = _UNITS.index(max_unit)
    value = float(size_kb)
    divisor = 1.0
    for index, unit in enumerate(_UNITS):
        if abs(value) < 1024 or index >= limit:
            return unit, divisor
        value /= 1024
        divisor *= 1024
    return max_unit, divisor  # pragma: no cover - 위 루프에서 반환됨


def _unavailable_text(prediction) -> str:
    reason_key = f"forecast.reason.{prediction.reason}" if prediction.reason else ""
    reason = i18n.t(reason_key) if reason_key else ""
    unavailable = i18n.t("forecast.unavailable")
    # 번역 키가 없으면 t()가 키를 그대로 돌려주므로, 그럴 땐 사유를 붙이지 않는다.
    if reason and reason != reason_key:
        return f"{unavailable}({reason})"
    return unavailable


def _estimate_parts(prediction) -> "tuple":
    """선 예측의 남은 시간 `(번역 열쇠, 숫자 글)` - 시간, 날, 해 중 읽기 쉬운 단위로."""

    if prediction.hours_to_full < 1:
        # 반올림해서 '약 0시간'이 되면 "이미 찼다"는 뜻인지 "곧"인지 모호하다.
        return "forecast.within_hour", ""
    if prediction.hours_to_full < 48:
        return "forecast.hours", f"{prediction.hours_to_full:.0f}"
    days = prediction.days_to_full
    if days < 365:
        return "forecast.days", f"{days:.0f}"
    # `약 2105일` 은 세어 봐야 안다. 해로 옮기고, 10년이 안 되면 소수 한 자리까지 -
    # `약 1년` 과 `약 1.9년` 은 다른 이야기다.
    years = days / 365
    return "forecast.years", f"{years:.1f}" if years < 10 else f"{years:.0f}"


def _estimate_text(prediction) -> str:
    key, number = _estimate_parts(prediction)
    return i18n.t(key, hours=number, days=number, years=number)


def format_prediction(prediction) -> str:
    """예측 하나를 짧은 표시 문자열로. 실패 사유도 사람이 읽게 옮긴다."""

    if not prediction.ok or prediction.hours_to_full is None:
        return _unavailable_text(prediction)
    return _estimate_text(prediction)


def _cell_prediction(prediction) -> str:
    """표 칸에 들어갈 예측 하나. 못 낸 예측은 이유를 한 낱말로 (`늘지 않음`) -
    `예측 불가(증가 추세 아님)` 은 칸을 두 줄로 접는다. 긴 말은 툴팁에 있다."""

    if _has_estimate(prediction):
        return _estimate_text(prediction)
    key = f"forecast.cell.{prediction.reason}" if prediction.reason else ""
    text = i18n.t(key) if key else ""
    # 번역 키가 없으면 t()가 키를 그대로 돌려준다.
    return text if text and text != key else i18n.t("forecast.unavailable")


def _has_estimate(prediction) -> bool:
    return bool(prediction.ok and prediction.hours_to_full is not None)


def forecast_has_estimate(forecast) -> bool:
    """예측이 하나라도 섰는가 - 칸을 흐리게 둘지는 글자가 아니라 이것으로 정한다."""

    if forecast is None:
        return False
    return any(map(_has_estimate, (forecast.imminent, forecast.short_trend, forecast.long_trend)))


def format_forecast_cell(forecast, imminent_hours: float = 48.0) -> str:
    """대시보드 `FULL 예상` 칸.

    임박했을 때는 시간 단위 하나만 크게 보여주고(그 순간엔 그게 유일하게
    중요한 정보다), 평상시에는 7일/30일 추세를 나란히 보여줘 추세가 빨라졌는지
    느려졌는지를 사람이 판단하게 한다."""

    if forecast is None:
        return i18n.t("common.none")
    if forecast.imminent.ok and forecast.imminent.hours_to_full is not None:
        if forecast.imminent.hours_to_full < imminent_hours:
            return format_prediction(forecast.imminent)

    short = _cell_prediction(forecast.short_trend)
    long = _cell_prediction(forecast.long_trend)
    # 둘이 같은 글자면 (`약 15일 / 약 15일`, 같은 이유로 못 냄) 한 번만 쓴다 -
    # 칸만 길어지고 읽는 사람이 얻는 정보는 같다.
    if short == long:
        return short
    if _has_estimate(forecast.short_trend) and _has_estimate(forecast.long_trend):
        # 단위가 같으면 '약' 과 단위도 한 번만 (`약 32 / 92일`) - 칸이 모자라 두 줄로 접히고 잘렸다 (2027-01).
        (key, first), (other, second) = _estimate_parts(forecast.short_trend), _estimate_parts(forecast.long_trend)
        if key == other:
            both = f"{first} / {second}"
            return i18n.t(key, hours=both, days=both, years=both)
    return i18n.t("forecast.pair", short=short, long=long)


def format_forecast_sentence(forecast, imminent_hours: float = 48.0) -> str:
    """글로 읽는 자리(계정 상세 · 할 일 안내)의 FULL 예상 - 숫자마다 어느 추세로 낸 것인지 붙인다."""

    cell = format_forecast_cell(forecast, imminent_hours)
    if forecast is None:
        return cell
    short, long = _cell_prediction(forecast.short_trend), _cell_prediction(forecast.long_trend)
    if short == long or cell == format_prediction(forecast.imminent):
        return cell
    return i18n.t("forecast.both", short=short, long=long)


def format_forecast_tooltip(forecast, window_hours: int) -> str:
    if forecast is None:
        return ""
    slope = forecast.imminent.slope_kb_per_hour
    slope_text = f"{slope:,.0f} KB/h" if slope else i18n.t("common.none")
    return i18n.t(
        "forecast.tooltip",
        short=format_prediction(forecast.short_trend),
        long=format_prediction(forecast.long_trend),
        window=window_hours,
        slope=slope_text,
    )


def epoch_date_text(stamp) -> str:
    """epoch 초(글자여도 된다)를 `2026-03-01` 로. 모르면 '-'."""

    try:
        return datetime.fromtimestamp(int(float(stamp))).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError, OverflowError):
        return i18n.t("common.none")


def format_bytes(size_bytes: Optional[int]) -> str:
    """byte 단위 크기를 사람이 읽는 문자열로 (파일 실제 크기 표시용)."""

    if size_bytes is None:
        return "-"
    value = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value):,} B"
            return f"{value:,.1f} {unit}"
        value /= 1024
    return f"{value:,.1f} TB"  # pragma: no cover - 위 루프에서 반환됨


def format_kb_delta(delta_kb: Optional[int]) -> str:
    """증감량 표시 - 부호를 명시하고 0은 '변화 없음'으로."""

    if delta_kb is None:
        return "-"
    if delta_kb == 0:
        return i18n.t("scan.no_change")
    sign = "+" if delta_kb > 0 else "-"
    return f"{sign}{format_kb(abs(delta_kb))}"


def format_tree_change(node) -> str:
    """트리 한 줄(`tree_view.TreeNode`)의 '지난 스캔 대비' 칸.

    - 계산으로 만든 줄(나머지·접은 줄)은 말하지 않는다 - 이전 세대의 자식 구성이
      같다는 보장이 없어 그럴듯하지만 틀린 수가 된다.
    - 견줄 스캔이 없으면 말하지 않는다.
    - 지난번에 없던 폴더는 '지난 스캔에 없던 것', 큰 파일은 '목록에 없던 파일' -
      파일은 지난 **상위 목록**에 없었다는 것까지만 안다 (그때는 작았을 수 있다)."""

    from . import tree_view

    if node.kind in (tree_view.REST, tree_view.MORE) or not node.compared:
        return i18n.t("common.none")
    if node.previous_kb is None:
        return i18n.t("large.new" if node.kind == tree_view.FILE else "tree.new")
    return format_kb_delta(node.delta_kb)


def format_large_file_change(item) -> str:
    """큰 파일(`large_files.LargeFile`)의 '지난 스캔 대비' 한 칸.

    지난 목록에 없었으면 '목록에 없던 파일' - "새로 생겼다"가 아니다 (그때는 작았을
    수 있다). 견줄 목록이 아예 없었으면(첫 스캔) 아무 말도 하지 않는다."""

    if item.previous_kb is not None:
        return format_kb_delta(item.size_kb - item.previous_kb)
    if getattr(item, "compared", True):
        return i18n.t("large.new")
    return i18n.t("common.none")


def path_tooltip(account, sample) -> str:
    """경로 칸 툴팁: 전체 경로 + 파일시스템/마운트 지점.

    `파일시스템` 열을 없앤 대신이다. 계정 대부분이 같은 파일시스템에 있어
    열로 두면 같은 값이 반복되며 자리만 차지했는데, 정작 확인하고 싶은
    순간(이 계정이 어느 볼륨인가)에는 여기 있으면 충분하다."""

    lines = [account.path]
    if sample is not None:
        if sample.filesystem:
            lines.append(i18n.t("dashboard.tip.filesystem", value=sample.filesystem))
        if sample.mount_point:
            lines.append(i18n.t("dashboard.tip.mount", value=sample.mount_point))
    return "\n".join(lines)


def size_tooltip(sample) -> str:
    """사용량/총량/남은 용량. 막대와 크기 칸 양쪽에 붙인다."""

    avail = sample.avail_kb
    return "\n".join(
        [
            i18n.t("dashboard.tip.used", value=format_kb(sample.used_kb)),
            i18n.t("dashboard.tip.total", value=format_kb(sample.total_kb)),
            i18n.t("dashboard.tip.free", value=format_kb(avail)),
        ]
    )


def scan_cpu_text(latest_run) -> str:
    """직전 스캔이 이 장비 CPU를 얼마나 썼는지.

    상세 스캔이 얼마나 무거운지는 계정 크기·파일 수·파일시스템에 따라
    달라서 **미리 예측할 수 없다.** 대신 실제로 돈 결과를 남겨 두면 다음
    실행 전에 "지난번엔 이 정도였다"로 판단할 수 있다.

    `top` 기준(코어 1개 = 100%)을 함께 적는 이유: 사용자가 top을 띄워 놓고
    대조할 때 숫자가 맞아야 하기 때문."""

    if not latest_run:
        return ""
    try:
        avg = latest_run["cpu_top_percent_avg"]
        peak = latest_run["cpu_top_percent_peak"]
        system_avg = latest_run["cpu_system_percent_avg"]
    except (KeyError, IndexError):
        return ""
    if avg is None or peak is None:
        return ""
    text = i18n.t(
        "scan.cpu_usage",
        avg=f"{avg:.0f}",
        peak=f"{peak:.0f}",
        system=f"{system_avg:.1f}" if system_avg is not None else "-",
    )

    # 메모리는 최고치만 붙인다. "스캔이 메모리를 위협했나"에 답하는 것은
    # 평균이 아니라 순간 최대다.
    try:
        rss_kb = latest_run["rss_peak_kb"]
        mem_pct = latest_run["memory_peak_percent"]
    except (KeyError, IndexError):
        return text
    if rss_kb:
        text += "  |  " + i18n.t(
            "scan.memory_usage",
            peak=format_kb(rss_kb),
            percent=f"{mem_pct:.1f}" if mem_pct is not None else "-",
        )
    return text


def text_width(text: str) -> int:
    """고정폭 글꼴에서 차지하는 칸 수 - 한글은 두 칸이다 (붙여 넣은 목록의 줄 맞춤)."""

    import unicodedata

    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
