"""앞으로 이레 동안 상세 스캔이 언제 도나 - 설정의 시간창과 이 장비의 crontab 을 겹친 계획.

실기에서 나온 말 (2026-12-07): "크론탭 현황도 GUI 에서 볼 수 있게, 계획된 스캐닝 스케줄링도
상세 스캔에서 가시성 좋게". 예전에는 상세 스캔 머리에 'cron: 수집·야간 스캔 모두 등록' 한 줄뿐이라
낮 줄이 빠졌는지, 밤 줄이 몇 시에 띄우는지, 주말·공휴일에는 어떻게 도는지 아무 데도 안 보였다.

여기는 수와 글만 낸다 (`gui.overview_page` 의 '스캔 일정' 카드가 그린다):

- `plan_week` - 오늘부터 이레, 날마다 0~24시 위의 구간 `(시작 시, 끝 시, 종류)`. 종류는
  `NIGHT` (밤 - 세게), `DAY` (낮 - 약하게, 부하 보며 쉼), `NIGHT_MISSING` (설정으로는 밤인데
  띄울 것이 없다 - cron 밤 줄도, 창이 밤을 지키는 설정도).
- `next_change` - 지금이 밤 시간이면 언제 닫히나, 아니면 다음 밤이 언제 열리나.
- `cron_chips` - 우리 crontab 줄 셋(수집 · 밤 · 낮)마다 알약 `(열쇠, 글, 종류, 툴팁)`.

시간은 15분 칸으로 본다 - 낮 cron 줄이 매시 15분에 띄우므로 그보다 잘게 볼 까닭이 없다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import List, Optional, Tuple

from . import cron_status, formatting, i18n, scan_window

NIGHT = "night"
DAY = "day"
NIGHT_MISSING = "night_missing"
KINDS = (NIGHT, DAY, NIGHT_MISSING)

SLOT_MINUTES = 15
SLOTS_PER_DAY = 24 * 60 // SLOT_MINUTES
DAYS = 7

# cron 을 못 읽을 때(모름) 낮 줄이 처음 띄운다고 볼 때 - `setup_cron.csh` 의 `15 6-21 * * *`.
DEFAULT_DAY_FIRST = (6, 15)
# 시간창 안팎을 볼 때 쓰는 평일 하루 (2026-01-06 화요일) - 주말 이어 돌기와 섞이지 않게.
_PLAIN_DAY = date(2026, 1, 6)

CHIP_KEYS = ("collector", "nightly", "daytime")


@dataclass
class PlanDay:
    day: date
    spans: List[Tuple[float, float, str]] = field(default_factory=list)   # (시작 시, 끝 시, 종류)
    off: bool = False        # 주말 이어 돌기 · 고른 공휴일 - 밤낮 없이 이어 돈다
    today: bool = False

    def kinds(self) -> List[str]:
        return [kind for _start, _end, kind in self.spans]


def window_hours(settings) -> Tuple[int, int]:
    return (int(getattr(settings, "detail_scan_window_start_hour", scan_window.DEFAULT_START_HOUR)),
            int(getattr(settings, "detail_scan_window_end_hour", scan_window.DEFAULT_END_HOUR)))


def _known(cron) -> bool:
    return cron is not None and cron.available


def nights_run(cron, settings) -> bool:
    """밤 실행을 띄울 것이 있나 - cron 밤 줄, 또는 창이 밤을 지키는 설정. 모르면 있다고 본다."""

    if not _known(cron):
        return True
    return cron.nightly or bool(getattr(settings, "gui_auto_nightly_scan", False))


def day_first(cron, settings) -> Optional[Tuple[int, int]]:
    """낮 스캔이 하루 중 처음 뜨는 `(시, 분)` - 낮 스캔을 안 하면 None.

    설정(`daytime_scan`)이 꺼졌거나 cron 에 낮 줄이 없으면 안 한다. cron 을 못 읽으면(모름)
    `setup_cron.csh` 그대로 본다."""

    if not getattr(settings, "daytime_scan", False):
        return None
    if not _known(cron):
        return DEFAULT_DAY_FIRST
    if not cron.daytime:
        return None
    return cron_status.first_fire(cron.entry("daytime").schedule) or DEFAULT_DAY_FIRST


def plan_week(now: datetime, settings, cron=None, days: int = DAYS) -> List[PlanDay]:
    """오늘부터 `days` 날 - 날마다 0~24시 위의 구간."""

    start_hour, end_hour = window_hours(settings)
    days_off = scan_window.weekend_through(settings)
    night_kind = NIGHT if nights_run(cron, settings) else NIGHT_MISSING
    first = day_first(cron, settings)
    first_minute = None if first is None else first[0] * 60 + first[1]
    result = []
    for offset in range(days):
        day = now.date() + timedelta(days=offset)
        midnight = datetime.combine(day, datetime.min.time())
        plan = PlanDay(day=day, off=bool(days_off) and days_off.is_off(day), today=offset == 0)
        current, since = None, 0
        for slot in range(SLOTS_PER_DAY + 1):
            kind = None
            if slot < SLOTS_PER_DAY:
                middle = midnight + timedelta(minutes=slot * SLOT_MINUTES + SLOT_MINUTES / 2)
                if scan_window.is_within_window(middle, start_hour, end_hour, days_off):
                    kind = night_kind
                elif first_minute is not None and middle.hour * 60 + middle.minute >= first_minute:
                    # 낮 실행은 첫 줄이 뜬 뒤로 밤이 열릴 때까지 (돌고 있으면 뒤 줄은 곧바로 끝난다).
                    kind = DAY
            if kind != current:
                if current is not None:
                    plan.spans.append((since * SLOT_MINUTES / 60, slot * SLOT_MINUTES / 60, current))
                current, since = kind, slot
        result.append(plan)
    return result


def next_change(now: datetime, settings) -> Tuple[bool, datetime]:
    """`(지금 밤 시간인가, 그것이 바뀌는 때)` - 밤이면 닫히는 때, 아니면 다음에 열리는 때."""

    start_hour, end_hour = window_hours(settings)
    days_off = scan_window.weekend_through(settings)
    if scan_window.is_within_window(now, start_hour, end_hour, days_off):
        return True, scan_window.next_window_end(now, end_hour, days_off, start_hour)
    # 쉬는 날 덩어리도 전날 start_hour 에 열린다 - 다음 start_hour 가 다음 열림이다.
    opens = now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    if opens <= now:
        opens += timedelta(days=1)
    return False, opens


def when_text(moment: datetime, now: datetime) -> str:
    """`오늘 22:00` / `내일 06:00` / `12/14(월) 06:00`."""

    clock = moment.strftime("%H:%M")
    days = (moment.date() - now.date()).days
    if days == 0:
        return i18n.t("plan.today_at", time=clock)
    if days == 1:
        return i18n.t("plan.tomorrow_at", time=clock)
    return f"{formatting.day_text(moment.date())} {clock}"


def left_text(seconds: float) -> str:
    """`40분` / `3시간` / `3시간 20분` / `2일`."""

    minutes = max(0, int(round(seconds / 60)))
    if minutes < 60:
        return i18n.t("plan.minutes", minutes=minutes)
    hours, rest = divmod(minutes, 60)
    if hours >= 48:
        return i18n.t("plan.days", days=round(minutes / 1440))
    if rest < 5 or hours >= 10:
        return i18n.t("plan.hours", hours=hours)
    return i18n.t("plan.hours_minutes", hours=hours, minutes=rest)


def change_text(now: datetime, settings) -> Tuple[str, str]:
    """'다음 밤 스캔' 칸의 `(제목, 값)`."""

    open_now, moment = next_change(now, settings)
    left = left_text((moment - now).total_seconds())
    if open_now:
        return i18n.t("plan.open"), i18n.t("plan.open_value", when=when_text(moment, now), left=left)
    return i18n.t("plan.next"), i18n.t("plan.next_value", when=when_text(moment, now), left=left)


def parallel_text(settings, night: bool) -> str:
    """`볼륨 8 × 8스레드` - 밤(주말이 다르면 덧붙임) 또는 낮."""

    if night:
        weekday = int(getattr(settings, "nightly_parallel_accounts", 8))
        weekend = int(getattr(settings, "weekend_parallel_accounts", weekday))
        threads = int(getattr(settings, "checkpoint_workers", 8))
        text = i18n.t("plan.parallel", volumes=weekday, threads=threads)
        if weekend != weekday:
            text += " " + i18n.t("plan.parallel_weekend", volumes=weekend)
        return text
    return i18n.t("plan.parallel",
                  volumes=int(getattr(settings, "daytime_parallel_volumes", 1)),
                  threads=int(getattr(settings, "daytime_walk_workers", 2)))


def span_text(day_label: str, start: float, end: float, kind: str) -> str:
    """구간 툴팁 - `12/07(월) 22:00~24:00 · 밤 (세게)`."""

    def clock(hours: float) -> str:
        whole = int(hours)
        return f"{whole:02d}:{int(round((hours - whole) * 60)):02d}"

    return i18n.t("plan.span", day=day_label, start=clock(start), end=clock(end),
                  kind=i18n.t(f"plan.kind.{kind}"))


def _night_fit(schedule: str, settings) -> str:
    """밤 cron 줄의 첫 시각이 시간창과 맞나 - `ok` / `late` (창 안이지만 늦게) / `outside` (창 밖)."""

    first = cron_status.first_fire(schedule)
    if first is None:
        return "ok"
    start_hour, end_hour = window_hours(settings)
    if first[0] == start_hour:
        return "ok"
    fire = datetime.combine(_PLAIN_DAY, datetime.min.time()).replace(hour=first[0], minute=first[1])
    if scan_window.is_within_window(fire, start_hour, end_hour, False):
        return "late"
    return "outside"


def cron_chips(cron, settings) -> List[Tuple[str, str, str, str]]:
    """crontab 줄마다 알약 `(열쇠, 글, 알약 종류, 툴팁)` - 아직 못 읽었으면 없음."""

    if cron is None:
        return []
    if cron.owner:
        return [("admin", i18n.t("plan.cron.admin", user=cron.owner), "soft",
                 i18n.t("plan.cron.admin_tip", user=cron.owner))]
    if not cron.available:
        return [("unknown", i18n.t("plan.cron.unknown"), "soft",
                 i18n.t("plan.cron.unknown_tip", error=cron.error or "-"))]
    start_hour, _end_hour = window_hours(settings)
    daytime_on = bool(getattr(settings, "daytime_scan", False))
    chips = []
    for key in CHIP_KEYS:
        entry = cron.entry(key)
        name = i18n.t(f"plan.cron.{key}")
        line = f"{entry.schedule}  {entry.command}".strip()
        if entry.state == cron_status.ON:
            text = f"{name} {cron_status.describe_schedule(entry.schedule)}"
            kind, tip = "done", i18n.t("plan.cron.on_tip", line=line)
            fit = _night_fit(entry.schedule, settings) if key == "nightly" else "ok"
            if fit != "ok":
                kind = "tier_warn" if fit == "late" else "tier_alert"
                text += " · " + i18n.t("plan.cron.window", hour=f"{start_hour:02d}")
                tip = i18n.t(f"plan.cron.{fit}_tip", line=line, hour=f"{start_hour:02d}")
            if key == "daytime" and not daytime_on:
                kind, text = "soft", f"{name} {i18n.t('plan.cron.setting_off')}"
                tip = i18n.t("plan.cron.day_off_tip")
        elif key == "nightly" and getattr(settings, "gui_auto_nightly_scan", False):
            text, kind, tip = f"{name} {i18n.t('plan.cron.by_window')}", "soft", i18n.t("cron.nightly_by_gui")
        elif key == "daytime" and not daytime_on:
            text, kind, tip = f"{name} {i18n.t('plan.cron.setting_off')}", "soft", i18n.t("plan.cron.day_off_tip")
        elif entry.state == cron_status.OFF:
            text, kind = f"{name} {i18n.t('plan.cron.off')}", "tier_warn"
            tip = i18n.t("plan.cron.off_tip", line=line)
        else:
            text = f"{name} {i18n.t('plan.cron.missing')}"
            kind = "tier_warn" if key == "daytime" else "tier_alert"
            tip = i18n.t("plan.cron.missing_tip")
        chips.append((key, text, kind, tip))
    return chips


def crontab_text(cron) -> str:
    """ⓘ 에 넣는 우리 crontab 줄 셋 - 줄마다 `수집  */15 * * * *  smvwp_cli.py collect  (걸림)`."""

    if cron is None:
        return ""
    if cron.owner:
        return i18n.t("plan.cron.admin_tip", user=cron.owner)
    if not cron.available:
        return i18n.t("plan.crontab_unknown", error=cron.error or "-")
    lines = [i18n.t("plan.crontab")]
    for key in CHIP_KEYS:
        entry = cron.entry(key)
        state = i18n.t(f"plan.state.{entry.state}")
        body = f"{entry.schedule}  {entry.command}".strip() if entry.state != cron_status.MISSING else ""
        lines.append(f"  {i18n.t(f'plan.cron.{key}')}  {body}  ({state})".replace("    ", "  "))
    return "\n".join(lines)
