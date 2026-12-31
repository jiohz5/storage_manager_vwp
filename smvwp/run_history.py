"""최근 이레 - 밤마다(낮마다) 무엇을 했고 왜 그렇게 끝났나 (Qt 없음).

2026-12-24 사용자 "최근 7일 밤에 한 일이 더 자세히 보여야 돼 - 오류로 끝남 · 사람이 멈춤으로 끝나기도 하고, 막대가 일부만 차
있는데 끝까지 완주라고만 되어 있고, 아침 시간창 끝에 멈춤이 뭐지, 그거에 대한 것도 자세히". 예전 카드는 실행마다 막대 하나와
상태 이름 하나였다. 그래서

- '완주' 는 **돌 계정을 다 돌았다**는 뜻이었지 다 끝냈다는 뜻이 아니었다 - 오류로 못 끝낸 계정이 있어도 완주였다.
- '사람이 멈춤' 은 안전 중지 단추 말고도 setup_cron 다시 걸기 · 부하 시험 · 창 닫기 · 잠금 잃음이 다 그 이름이었다.
- 마지막 일곱 **실행**이라 낮 스캔이 섞이면 사나흘 치였고, 돌지 않은 밤은 아예 줄이 없었다.

여기서는 밤(주말 · 공휴일은 이어진 한 구간) 하나가 한 칸이다. 그 안의 실행마다 왜 끝났는지 한두 문장(`ending`), 계정마다
그 밤의 결과 한 줄(`Stretch.rows` - 실행이 여럿이면 합쳐서). 재료는 `night_story.history`."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from . import i18n, night_story, pass_time, read_speed, scan_overview, scan_window
from .formatting import length_text
from .night_story import (
    OUT_CARRY, OUT_CUT, OUT_DONE, OUT_FAILED, OUT_NOT_REACHED, OUT_RUNNING, OUT_SKIPPED, OUT_UNAVAILABLE, Story,
)
from .scan_store import run_accounts as journal
from .scan_store import runs

DAYS = 7
KIND_NIGHT = "night"
KIND_HOLIDAY = "holiday"
KIND_DAY = "day"

# 끝난 꼴 - `scan_store.runs.END_*` 에, 옛 기록과 '다 돈' 실행을 가른 것을 더한다 (글은 `history.end.<꼴>.*`).
ALL_DONE = "all_done"        # 맡은 계정을 모두 끝냄
PARTLY = "partly"            # 다 돌았지만 못 끝낸 계정이 있음 (예전에는 이것도 '끝까지 완주')
NOTHING = "nothing"          # 돌 계정이 없었음
RUNNING = "running"
STOP_UNKNOWN = "stop_unknown"    # 판 .24.2 전 - 누가 멈췄는지 남기지 않았다
ERROR_UNKNOWN = "error_unknown"
MISSING = "missing"          # 그 밤에 실행 기록이 없다
NOT_YET = "not_yet"          # 밤이 막 열렸다 - 실행이 뜨기를 기다린다

_TONES = {
    ALL_DONE: "tier_normal", PARTLY: "tier_alert", NOTHING: "soft", RUNNING: "doing", runs.END_WINDOW: "soft",
    runs.END_NIGHT_OPENS: "soft", runs.END_LEFT: "tier_alert", runs.END_ERROR: "tier_emergency", ERROR_UNKNOWN: "tier_emergency",
    runs.END_KILLED: "tier_emergency", MISSING: "tier_emergency", runs.END_LOCK_LOST: "tier_warn", NOT_YET: "soft",
}

# 결과 이름 -> 알약 색. 앞에서부터 급한 차례 - 표의 줄도 이 차례다.
BY_RULE = "by_rule"          # 옛 기록 (판 .26.2 까지) - 평일 밤에는 열지 않던 백업. '차례 못 옴' 이 아니다
NO_ROOTS = "no_roots"        # 담기는 위치가 없어 재지 않는 백업 계정 - '이미 끝냄' 이 아니다
QUEUED = "queued"            # 도는 실행에서 차례를 기다리는 계정
RESULTS = (
    (OUT_FAILED, "tier_emergency"), (OUT_CUT, "tier_emergency"), (OUT_UNAVAILABLE, "tier_alert"),
    (OUT_RUNNING, "doing"), (QUEUED, "soft"), (OUT_CARRY, "tier_warn"), (OUT_NOT_REACHED, "tier_alert"),
    (OUT_DONE, "tier_normal"),
    (OUT_SKIPPED, "soft"), (BY_RULE, "soft"), (NO_ROOTS, "stale"),
)
RESULT_KINDS = dict(RESULTS)
_ORDER = {name: index for index, (name, _kind) in enumerate(RESULTS)}

# 바로 이어 다시 시작한 것으로 볼 틈 (setup_cron 은 멈추기를 기다렸다 곧 띄우고, 끊긴 밤 스캔은 15분 수집이 다시
# 띄운다 - `revive`. 끊긴 때는 마지막 흔적이라 몇 분 이르다).
RESTART_GAP = timedelta(minutes=20)
# 창이 닫히기 이만큼 전에 끝났으면 '일찍 끝났다' 고 말한다.
EARLY = timedelta(minutes=10)
# 창이 열리고 이만큼 지나도 실행이 없으면 '안 돎' - 연휴 구간이 사나흘 뒤에야 닫히기를 기다리지 않는다.
START_GRACE = timedelta(minutes=30)
NAMES_SHOWN = 4


@dataclass
class Ending:
    """실행 하나가 왜 · 어떻게 끝났나."""

    code: str
    chip: str
    tone: str
    text: str


@dataclass
class Row:
    """그 밤의 계정 하나 - 실행이 여럿이면 합친 것."""

    account_id: str
    name: str
    backup: bool
    result: str
    spans: List[Tuple[datetime, Optional[datetime]]] = field(default_factory=list)
    seconds: float = 0.0
    done_dirs: Optional[int] = None    # 모르면 (도는 중 · 끊김) None
    left_dirs: Optional[int] = None
    unread: int = 0
    why: Tuple[str, Dict[str, str]] = ("", {})
    position: int = 0             # 그 밤의 차례
    speeds: List["read_speed.Speed"] = field(default_factory=list)    # 실행마다 얼마나 빨리 읽었나

    @property
    def speed(self) -> Optional["read_speed.Speed"]:
        return read_speed.joined(self.speeds)


@dataclass
class Stretch:
    """한 밤 · 한 휴일 구간 · 하루 낮."""

    kind: str
    opens: datetime
    closes: datetime
    runs: List[Story] = field(default_factory=list)    # 시작한 차례
    missing: bool = False                              # 돌았어야 하는데 기록이 없다 (지금 열린 창도 - `START_GRACE`)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.opens:%Y%m%d%H}"

    @property
    def running(self) -> bool:
        return any(story.running for story in self.runs)

    @property
    def dated(self) -> Optional[datetime]:
        """사나흘 이어지는 휴일 구간이면 여는 때 (시각에 날짜를 붙일 기준), 하룻밤 · 하루 낮이면 None."""

        return self.opens if self.kind == KIND_HOLIDAY else None

    def rows(self) -> List[Row]:
        """계정마다 한 줄, 급한 것부터 (오류 · 끊김 · 경로 · 이어서 · 차례 못 옴 · 끝냄)."""

        merged: Dict[str, Row] = {}
        for story in self.runs:
            for block in story.blocks:
                _merge(merged, block, story)
        return sorted(merged.values(), key=lambda row: (
            _ORDER.get(row.result, 99), row.spans[0][0] if row.spans else self.closes, row.position))

    def usage(self):
        """이 밤이 세기마다 돈 시간 (`loadguard.Usage`) - 실행마다의 합. 모르면 None."""

        from . import loadguard

        total = loadguard.Usage()
        for story in self.runs:
            if story.usage is not None:
                total.add(story.usage)
        return total if total.total > 0 else None


def _merge(merged: Dict[str, Row], block, story: Story) -> None:
    result = block.outcome
    if result == OUT_NOT_REACHED:
        result = BY_RULE if block.note == journal.NOTE_BACKUP_DAY else QUEUED if story.running else result
    elif block.result == night_story.RESULT_NO_ROOTS:
        result = NO_ROOTS
    row = merged.get(block.account_id)
    if row is None:
        row = merged[block.account_id] = Row(block.account_id, block.name, block.backup, result, why=block.why,
                                             position=block.position)
    elif block.started is not None or (not row.spans and result not in (OUT_SKIPPED, NO_ROOTS)):
        # 뒤 실행이 실제로 잰 것이 그 밤의 결과다 - 이미 끝내 건너뛴 것 · 차례만 깔린 것이 앞의 결과를 덮지 않는다
        row.result, row.why = result, block.why
    if block.started is None:
        return
    # 끝을 못 적은 계정은 그 실행의 마지막 흔적까지, 도는 중이면 지금까지
    ended = block.ended or (None if story.running else story.ended)
    row.spans.append((block.started, ended))
    row.seconds += max(0.0, ((ended or story.now or block.started) - block.started).total_seconds())
    if block.done_dirs is not None:
        row.done_dirs = int(row.done_dirs or 0) + int(block.done_dirs)
    row.unread += block.unread
    row.left_dirs = block.left_dirs
    if block.speed is not None:
        row.speeds.append(block.speed)


# -- 밤으로 묶기 ---------------------------------------------------------------

def stretches(stories: Sequence[Story], settings, now: Optional[datetime] = None, days: int = DAYS) -> List[Stretch]:
    """최근 `days` 일의 밤 · 휴일 구간 (새것부터) - 실행이 없던 밤도 (기록이 시작되기 전의 밤은 뺀다). 지금 열린 창이
    있으면 맨 앞."""

    now = now or datetime.now()
    start_hour, end_hour = settings.detail_scan_window_start_hour, settings.detail_scan_window_end_hour
    weekend = scan_window.weekend_through(settings)
    length = timedelta(hours=(end_hour - start_hour) % 24 or 24)
    nights = sorted((story for story in stories if story.mode in night_story.NIGHT_MODES and story.started),
                    key=lambda story: story.started)
    first = min((story.started for story in stories if story.started), default=None)
    out: List[Stretch] = []
    since = now - timedelta(days=days)
    for opens, closes in scan_overview.windows(since, start_hour, end_hour, weekend):
        if opens > now:
            break
        if out and opens < out[-1].closes:       # pragma: no cover - 창은 겹치지 않는다
            continue
        block = scan_window.weekend_block(opens, start_hour, end_hour, weekend)
        if block is not None:
            opens = block[0]                      # 첫 창은 `since` 로 잘려 온다
        elif closes - opens < length:
            opens = closes - length
        mine = [story for story in nights if opens - EARLY <= story.started < closes]
        known = first is not None and first < opens        # 이 밤 앞에도 기록이 있다
        if not mine and not known and closes <= now:
            continue
        out.append(Stretch(
            KIND_HOLIDAY if closes - opens > length else KIND_NIGHT, opens, closes, mine,
            missing=not mine and known and now - opens >= START_GRACE))
    return list(reversed(out))


def days_of(stories: Sequence[Story], settings, now: Optional[datetime] = None, days: int = DAYS) -> List[Stretch]:
    """최근 `days` 일에 낮에 돈 실행 - 날짜마다 (새것부터). 돌지 않은 날은 넣지 않는다. 밤 세기로 연 낮 실행
    (`scan --now --full`)도 - 어느 밤에도 들지 않아 빠질 뻔했다."""

    now = now or datetime.now()
    opens_at, closes_at = settings.detail_scan_window_end_hour, settings.detail_scan_window_start_hour
    weekend = scan_window.weekend_through(settings)

    def by_day(story: Story) -> bool:
        return story.mode == night_story.MODE_DAY or not any(
            scan_window.is_within_window(moment, closes_at, opens_at, weekend)
            for moment in (story.started, story.started + EARLY))

    out: Dict[datetime, Stretch] = {}
    for story in sorted((story for story in stories if story.started and by_day(story)),
                        key=lambda story: story.started):
        if story.started < now - timedelta(days=days):
            continue
        day = story.started.replace(hour=0, minute=0, second=0, microsecond=0)
        item = out.setdefault(day, Stretch(KIND_DAY, day.replace(hour=opens_at), day.replace(hour=closes_at)))
        item.runs.append(story)
    return list(reversed(out.values()))


# -- 글 -----------------------------------------------------------------------

def title(stretch: Stretch, now: datetime) -> str:
    """`12/23(수) 밤` · `12/18(금) 밤 ~ 12/21(월) 아침` · `12/23(수) 낮`, 지금 열린 창이면 앞에 `지금 · `."""

    day = scan_overview.day_text
    if stretch.kind == KIND_DAY:
        text = i18n.t("history.title.day", day=day(stretch.opens))
    elif stretch.kind == KIND_HOLIDAY:
        text = i18n.t("history.title.holiday", day=day(stretch.opens), last=day(stretch.closes))
    else:
        text = i18n.t("history.title.night", day=day(stretch.opens))
    if (stretch.running or not stretch.runs) and stretch.opens <= now < stretch.closes:
        return i18n.t("history.title.now", title=text)
    return text


def run_name(story: Story, now: Optional[datetime] = None) -> str:
    """실행 하나를 부르는 말 - 어젯밤에 시작했으면 `지난밤`, 그 전이면 `12/25(금) 밤`, 낮에 돈 것은 `12/30(수) 낮`.

    2026-12-31 까지 휴일 구간의 실행은 언제나 '지난 주말' 이었다 - 신정 연휴 아침에 어젯밤 것을 그렇게 부르면 일주일 전
    주말로 읽힌다. 같은 날 사용자가 '이 밤' 을 오늘 밤으로 읽은 것과 같은 일이라, 헷갈릴 수 있으면 날짜로 부른다."""

    if story.running:
        return i18n.t("night.title.now")
    now = now or datetime.now()
    started = story.started or now
    if story.mode == night_story.MODE_DAY or (story.mode == night_story.MODE_WEEKEND and 6 <= started.hour < 18):
        return i18n.t("history.title.day", day=scan_overview.day_text(started))
    evening = started - timedelta(hours=12)        # 자정 뒤에 다시 띄운 실행도 그 전날 밤의 것
    if (now.date() - evening.date()).days <= 1:
        return i18n.t("night.title.night")
    return i18n.t("history.title.night", day=scan_overview.day_text(evening))


def clock(moment: Optional[datetime], beside: Optional[datetime] = None) -> str:
    """`06:00` - `beside` 와 날짜가 다르면 `12/24 06:00`."""

    if moment is None:
        return "?"
    if beside is not None and moment.date() != beside.date():
        return moment.strftime("%m/%d %H:%M")
    return moment.strftime("%H:%M")


def span_text(start: Optional[datetime], end: Optional[datetime], dated: Optional[datetime] = None) -> str:
    """`22:00 → 06:00`, 끝이 없으면 `22:00 →`. `dated` (`Stretch.dated`) 를 주면 날이 바뀐 시각에 날짜를 붙인다 -
    사나흘짜리 구간에서 `05:10 → 09:00` 은 어느 날인지 모른다."""

    if start is None:
        return "-"
    last = "" if end is None else clock(end, start if dated is not None else None)
    return f"{clock(start, dated)} → {last}".rstrip()


def run_when(story: Story, dated: Optional[datetime] = None) -> str:
    """`22:00 → 06:00 · 8시간`, 휴일 구간이면 `22:00 → 12/19 13:12 · 15시간 12분`."""

    if story.started is None:
        return "-"
    if story.running:
        spent = ((story.now or datetime.now()) - story.started).total_seconds()
        if spent < 60:
            return i18n.t("history.when_just", start=clock(story.started, dated))
        return i18n.t("history.when_running", start=clock(story.started, dated), length=length_text(spent))
    return i18n.t("history.when", span=span_text(story.started, story.ended, dated),
                  length=length_text((story.ended - story.started).total_seconds()))


def run_kind(story: Story) -> str:
    """`밤 스캔` · `낮 스캔` · `창에서 연 스캔 · 고른 계정 2개`."""

    kind = i18n.t({"cron": "scan.kind.cron", "daytime": "scan.kind.daytime", "gui": "scan.kind.gui",
                   "terminal": "scan.kind.terminal"}.get(story.triggered_by, "scan.kind.other"))
    return i18n.t("history.kind_picked", kind=kind, count=story.picked) if story.picked else kind


def names_text(names: Sequence[str], limit: int = NAMES_SHOWN) -> str:
    """`A, B, C, D 밖 3개`."""

    shown = ", ".join(names[:limit])
    if len(names) <= limit:
        return shown
    return i18n.t("history.names_more", names=shown, count=len(names) - limit)


def _names(story: Story, *outcomes: str) -> List[str]:
    return [block.name for block in story.blocks if block.outcome in outcomes
            and not (block.outcome == OUT_NOT_REACHED and block.note == journal.NOTE_BACKUP_DAY)]


def end_code(story: Story) -> str:
    """왜 끝났나 - 남긴 까닭이 먼저, 없으면(판 .24.2 전) 상태와 계정들의 결과로."""

    if story.running:
        return RUNNING
    if story.end_code and story.end_code != runs.END_STOP:
        return story.end_code
    if story.end_code == runs.END_STOP or story.status == "stopped":
        who = story.end_detail.split(" ", 1)[0] if story.end_detail else ""
        return f"stop_{who}" if who in _STOPS else STOP_UNKNOWN
    if story.status == "paused":
        return runs.END_NIGHT_OPENS if story.mode == night_story.MODE_DAY else runs.END_WINDOW
    if story.status == "error":
        return ERROR_UNKNOWN
    counts = Counter(block.outcome for block in story.blocks)
    if story.blocks and not counts[OUT_DONE] and set(counts) <= {OUT_SKIPPED, OUT_NOT_REACHED}:
        return NOTHING
    if counts[OUT_FAILED] or counts[OUT_CUT] or counts[OUT_UNAVAILABLE]:
        return PARTLY
    return ALL_DONE


_STOPS = (runs.STOP_GUI, runs.STOP_TERMINAL, runs.STOP_CLOSED, runs.STOP_SETUP_CRON, runs.STOP_LOADTEST,
          runs.STOP_PICK)


def ending(story: Story, closes: Optional[datetime] = None, later: Optional[Story] = None,
           dated: Optional[datetime] = None) -> Ending:
    """끝난 꼴을 알약과 한두 문장으로. `closes` 는 그 밤의 창이 닫히는 때, `later` 는 바로 다음 실행, `dated` 는
    `Stretch.dated`."""

    code = end_code(story)
    end = clock(story.ended, dated)
    who = story.end_detail.partition(" ")[2] if story.end_code == runs.END_STOP else ""
    values = {"end": end, "who": f" ({who})" if who else ""}
    if code == runs.END_ERROR:
        error, _sep, text = story.end_detail.partition(" ")
        values.update(code=error or "-", text=text or "-")
    done, failed = _names(story, OUT_DONE), _names(story, OUT_FAILED, OUT_CUT, OUT_UNAVAILABLE)
    carry, waiting = _names(story, OUT_CARRY), _names(story, OUT_NOT_REACHED)
    values.update(done=len(done), failed=len(failed), failed_names=names_text(failed))
    chip = i18n.t(f"history.end.{code}.chip", **values)
    parts = [i18n.t(f"history.end.{code}.text", **values)]
    if code in (ALL_DONE, PARTLY, NOTHING) and closes is not None and closes - story.ended >= EARLY:
        parts.append(i18n.t("history.end.early", closes=clock(closes, story.ended),
                            gap=length_text((closes - story.ended).total_seconds())))
    if code not in (ALL_DONE, NOTHING, RUNNING):
        if failed and code != PARTLY:
            parts.append(i18n.t("history.end.failed", count=len(failed), names=names_text(failed)))
        if carry:
            parts.append(i18n.t("history.end.carry", count=len(carry), names=names_text(carry)))
        if waiting:
            parts.append(i18n.t("history.end.waiting", count=len(waiting), names=names_text(waiting)))
    if later is not None and not later.picked and code not in (ALL_DONE, PARTLY, NOTHING, RUNNING) \
            and timedelta(0) <= later.started - story.ended <= RESTART_GAP:
        parts.append(i18n.t("history.end.again", at=clock(later.started, story.ended)))
    return Ending(code, chip, _TONES.get(code, "tier_warn"), " ".join(parts))


def endings(stretch: Stretch) -> List[Tuple[Story, Ending]]:
    """그 밤의 실행마다 `(실행, 왜 끝났나)`, 시작한 차례로."""

    out = []
    for index, story in enumerate(stretch.runs):
        later = stretch.runs[index + 1] if index + 1 < len(stretch.runs) else None
        # 낮은 채워야 할 창이 아니다 - 일찍 끝났다고 말할 것이 없다
        out.append((story, ending(story, None if stretch.kind == KIND_DAY else stretch.closes, later, stretch.dated)))
    return out


def empty_text(stretch: Stretch) -> Ending:
    """실행이 없는 밤 - 돌았어야 하는데 안 돌았나, 막 열려 뜨기를 기다리나."""

    code = MISSING if stretch.missing else NOT_YET
    return Ending(code, i18n.t(f"history.end.{code}.chip"), _TONES[code], i18n.t(f"history.end.{code}.text"))


def result_chips(rows: Sequence[Row]) -> List[Tuple[str, str, str]]:
    """그 밤의 계정들 `(글, 툴팁, 알약 종류)` - 끝냄부터 (끝난 것이 먼저 읽히게), 그다음 급한 것."""

    counts: Dict[str, List[str]] = {}
    for row in rows:
        counts.setdefault(row.result, []).append(row.name)
    chips = []
    for name, kind in sorted(RESULTS, key=lambda item: item[0] != OUT_DONE):
        names = counts.get(name, [])
        if names or name == OUT_DONE:
            chips.append((i18n.t(f"history.result.{name}", count=len(names)),
                          "\n".join([i18n.t(f"history.result.{name}_tip")] + ([", ".join(names)] if names else [])),
                          kind if names else "soft"))
    return chips


def strength_chip(stretch: Stretch) -> Optional[Tuple[str, str, str]]:
    """그 밤이 건 세기로 얼마나 돌았나 `(글, 툴팁, 알약 종류)`. 모르거나 낮이면 None."""

    usage = stretch.usage() if stretch.kind != KIND_DAY else None
    if usage is None or not usage.top:
        return None
    share = int(round(100 * usage.full_share))
    holds = sum(len(story.holds) for story in stretch.runs)
    tip = i18n.t("history.strength_tip", top=usage.top, share=share, holds=holds,
                 lowered=length_text(usage.lowered), level=usage.longest_lowered() or "-",
                 held=length_text(usage.held))
    text = i18n.t("history.strength", top=usage.top, share=share)
    if share < 50 and usage.longest_lowered():
        text = i18n.t("history.strength_low", top=usage.top, share=share, level=usage.longest_lowered())
    return text, tip, "tier_normal" if share >= 90 else "tier_warn" if share >= 50 else "tier_alert"


def row_chip(row: Row) -> Tuple[str, str]:
    """표의 결과 칸 `(글, 알약 종류)`."""

    return i18n.t(f"history.row.{row.result}"), RESULT_KINDS.get(row.result, "soft")


def row_when(row: Row, dated: Optional[datetime] = None) -> str:
    """`22:00 → 01:40` - 실행이 여럿이면 `, ` 로."""

    return ", ".join(span_text(start, end, dated) for start, end in row.spans) or "-"


def row_took(row: Row) -> str:
    return length_text(row.seconds) if row.spans and row.seconds else "-"


def row_dirs(row: Row) -> str:
    """`1,200 · 남은 300`."""

    if not row.spans or row.done_dirs is None:
        return "-"
    if row.left_dirs and row.result != OUT_DONE:
        return i18n.t("history.dirs_left", done=f"{row.done_dirs:,}", left=f"{row.left_dirs:,}")
    return f"{row.done_dirs:,}"


def row_files(row: Row) -> Tuple[str, str]:
    """읽은 파일 `(5.0억 · 남은 폴더 300, 툴팁)`. 바뀐 폴더만 읽은 백업은 `164만 (전체 1.9억)`, 파일 수를 모르는 옛
    실행이면 잰 폴더로."""

    dirs = row_dirs(row)
    speed = row.speed
    if speed is None or speed.count is None:
        return ("-" if dirs == "-" else i18n.t("history.dirs", dirs=dirs)), ""
    tip = read_speed.files_tip(speed)
    if dirs != "-":
        tip += "\n" + i18n.t("overview.night.units", done=dirs)
    files, whole = read_speed.files_text(speed), read_speed.whole_text(speed)
    if speed.read is None:
        files = i18n.t("rate.whole", count=files)
    elif whole:
        files = f"{files} ({whole})"
    if row.left_dirs and row.result != OUT_DONE:
        files = i18n.t("history.files_left", files=files, left=f"{row.left_dirs:,}")
    return files, tip


def row_why(row: Row) -> Tuple[str, str]:
    """까닭 `(글, 툴팁)` - 오류면 무슨 일인지 사람 말로 (`error_report.kind_of`), 자리와 예외 글은 툴팁에."""

    key, values = row.why
    full = i18n.t(f"night.why.{key}", **values) if key else ""
    text = "" if row.result == OUT_DONE and key not in night_story.WHY_JOINED_KINDS else full
    if key == night_story.WHY_ERROR:
        from . import error_report

        parsed = error_report.parse_note(f"{values.get('code', '')} {values.get('text', '')}")
        kind = error_report.kind_of(parsed["error_type"], parsed["text"])
        text = i18n.t("history.row.error", title=i18n.t(f"report_issue.why.{kind}.title"), code=values.get("code", "-"))
    if row.unread:
        text = f"{text} {i18n.t('history.unread', count=f'{row.unread:,}')}".strip()
    return text, full


@dataclass
class Line:
    """표의 줄 하나 - 잰 계정은 계정마다, 시작하지 못한 계정은 까닭이 같으면 한 줄에."""

    rows: List[Row]
    why: str = ""
    tip: str = ""


def lines(rows: Sequence[Row]) -> List[Line]:
    out: List[Line] = []
    waiting: Dict[Tuple[str, str], Line] = {}
    for row in rows:
        why, tip = row_why(row)
        if row.spans:
            out.append(Line([row], why, tip))
            continue
        line = waiting.get((row.result, why))
        if line is None:
            line = waiting[(row.result, why)] = Line([], why, tip)
            out.append(line)
        line.rows.append(row)
    return out


# 이보다 짧은 빈 때는 그림에 말하지 않는다 (걸기 전에 '쉴 때' 를 재는 1분 남짓 등).
SHORT_REST = timedelta(minutes=5)


def rests(stretch: Stretch, now: datetime) -> List[Tuple[datetime, datetime, str]]:
    """돌지 않은 때와 왜 `(시작, 끝, 글)` - 그림의 빈 곳이 무엇인지 말하게. 낮은 비어 있어도 되는 때라 글이 없다."""

    if stretch.kind == KIND_DAY:
        return [(start, end, "") for start, end, _text in _rests(stretch, now)]
    return _rests(stretch, now)


def _rests(stretch: Stretch, now: datetime) -> List[Tuple[datetime, datetime, str]]:
    until = min(stretch.closes, now)
    if not stretch.runs:
        text = i18n.t("history.rest.missing" if stretch.missing else "history.rest.before")
        return [(stretch.opens, until, text)] if until - stretch.opens >= SHORT_REST else []
    out = []
    at, text = stretch.opens, i18n.t("history.rest.before")
    for story, end in endings(stretch):
        if story.started - at >= SHORT_REST:
            out.append((at, story.started, text))
        if story.running:
            return out
        at = max(at, story.ended)
        text = i18n.t("history.rest.done" if end.code in (ALL_DONE, PARTLY, NOTHING) else "history.rest.stopped")
    if until - at >= SHORT_REST:
        out.append((at, until, text))
    return out


def placed(stretch: Stretch, now: datetime) -> List[Tuple[int, "night_story.Block", datetime]]:
    """그 밤에 돈 계정들을 겹치지 않게 줄에 `[(줄, 계정 칸, 끝)]` - 실행이 여럿이면 줄을 함께 쓴다. 끝을 못 적은 계정은
    그 실행의 끝까지."""

    return [(lane, block, block.ended or story.ended or now)
            for story in stretch.runs for lane, block in story.placed()]


# -- 지금 도는 스캔 --------------------------------------------------------------

@dataclass
class Live:
    """지금 도는 실행의 계정 하나 - 어디까지 왔고 얼마나 남았나."""

    account_id: str
    name: str
    result: str
    fraction: float = 0.0                      # 이번 바퀴를 얼마나 왔나 - 시간으로 (모르면 폴더 수로)
    run_fraction: float = 0.0                  # 그 가운데 이 실행의 몫
    done_dirs: int = 0
    total_dirs: int = 0
    run_dirs: int = 0                          # 이 실행에서 잰 폴더
    started: Optional[datetime] = None
    ended: Optional[datetime] = None
    left_seconds: Optional[float] = None       # 지난 바퀴에 남은 폴더들에 든 시간으로 (모르면 None)
    first: bool = False                        # 첫 바퀴라 그 시간이 어림이다 (`first_pass`)
    speed: Optional["read_speed.Speed"] = None  # 여기까지 얼마나 빨리 읽었나


def live_rows(story: Story, overview, slower: float = 1.0) -> List[Live]:
    """도는 실행의 계정마다 - 재는 중 · 기다림 · 끝난 것 차례. 재는 중인 계정의 진행과 남은 시간은 방금 읽은 것
    (`night_story.live`), 나머지는 현황(`scan_overview`)의 이번 바퀴. `slower` 는 지금 세기가 지난 바퀴보다 몇 배
    느린가 (낮)."""

    coverage = {item.account_id: item for item in (overview.accounts if overview is not None else ())}
    now = story.now or datetime.now()
    out = []
    for block in story.blocks:
        result = block.outcome
        if result == OUT_NOT_REACHED:
            result = BY_RULE if block.note == journal.NOTE_BACKUP_DAY else QUEUED
        item = coverage.get(block.account_id)
        row = Live(block.account_id, block.name, result, started=block.started, ended=block.ended, speed=block.speed)
        if item is not None:
            row.done_dirs, row.total_dirs, row.fraction = item.done_dirs, item.total_dirs, item.fraction
        if block.pass_dirs is not None:               # 방금 읽은 것 - 현황의 결과 파일은 30초마다다
            row.done_dirs, row.total_dirs = block.pass_dirs
            row.fraction = row.done_dirs / row.total_dirs
        if result == OUT_DONE:
            row.fraction, row.run_dirs = 1.0, int(block.done_dirs or 0)
        elif result == QUEUED and item is not None and item.state == scan_overview.DONE:
            row.fraction, row.done_dirs = 0.0, 0      # 앞 바퀴를 끝낸 계정 - 이 실행에서는 처음부터
        elif result == OUT_RUNNING and block.started is not None:
            row.run_dirs = int(block.done_dirs or 0)
            row.run_fraction = min(row.fraction, row.run_dirs / row.total_dirs) if row.total_dirs else 0.0
            if block.pass_left is not None:
                whole = block.pass_spent + block.pass_left
                row.left_seconds, row.first = block.pass_left * max(1.0, slower), block.pass_first
                if whole > 0:
                    row.fraction = block.pass_spent / whole
                    row.run_fraction = min(row.fraction, (now - block.started).total_seconds() / whole)
        out.append(row)
    order = {OUT_RUNNING: 0, QUEUED: 1, OUT_CARRY: 2, OUT_FAILED: 2, OUT_CUT: 2, OUT_UNAVAILABLE: 2, OUT_DONE: 3}
    return sorted(out, key=lambda row: order.get(row.result, 4))


def _clock(entry, outcome: str = "", block=None) -> Optional[Tuple[float, float]]:
    """계정 하나의 이번 바퀴에 `(든 시간, 다 재면 드는 시간)` 초 - 얼마나 걸릴지 모르면 None (한 번도 끝낸 적 없고 아직
    표본도 없다). `block` 은 도는 실행의 그 계정 (`night_story`)."""

    size, spent, left = pass_time.clock_of(entry)
    if block is not None and block.pass_left is not None:       # 방금 읽은 것 (`night_story.live`)
        spent, left = block.pass_spent, block.pass_left
    if outcome == OUT_DONE:
        size = size or block.seconds or 0.0
        return size, size
    if left is not None:
        return spent, spent + left
    return (0.0, size) if size else None


def time_parts(entries) -> Optional[List[Tuple[float, float]]]:
    """하는 중인 계정들 (`entries`, 스냅샷의 줄) 마다 `(든 시간, 다 재면 드는 시간)` - 하는 중이 아닌 계정은 `(0, 0)`.
    하나라도 모르면 None (화면은 폴더 수로 낸다)."""

    parts = [_clock(entry) if entry.baseline_total else (0.0, 0.0) for entry in entries]
    return None if any(part is None for part in parts) else parts


def time_share(entries, story: Optional[Story] = None) -> Optional[float]:
    """머리의 진행률 (0 ~ 1) - **시간으로** 얼마나 왔나. `story` (도는 실행) 를 주면 그것이 맡은 계정들, 없으면 하다 만
    계정들. `entries` 는 스냅샷의 계정들.

    폴더 수로 내면 작은 폴더 수백 개를 먼저 재고 90% 라 하는데 큰 폴더 몇 개에 시간의 절반이 남는다. 하나라도 얼마나
    걸릴지 모르면 None."""

    if story is None:
        parts = time_parts(entries)
    else:
        by_id = {entry.account_id: entry for entry in entries}
        parts = [_clock(by_id[block.account_id], block.outcome, block) for block in story.blocks
                 if block.account_id in by_id and block.outcome != OUT_SKIPPED
                 and block.note != journal.NOTE_BACKUP_DAY]
    if parts is None or any(part is None for part in parts):
        return None
    whole = sum(size for _spent, size in parts)
    return sum(spent for spent, _size in parts) / whole if whole > 0 else None


def live_totals(story: Story, entries) -> Tuple[int, int]:
    """도는 실행이 맡은 계정들의 `(잰 폴더, 잴 폴더)` - 머리의 숫자. 예전에는 모든 계정의 합이라, 계정 둘을 골라
    돌려도 다른 계정들의 몫이 섞였다. `entries` 는 스냅샷의 계정들. 한 번도 안 잰 계정이 끼어 있으면 잴 폴더 수를
    몰라 `(0, 0)` - 지어낸 % 를 보이지 않는다."""

    by_id = {entry.account_id: entry for entry in entries}
    done = total = 0
    for block in story.blocks:
        entry = by_id.get(block.account_id)
        if entry is None or block.outcome == OUT_SKIPPED or block.note == journal.NOTE_BACKUP_DAY:
            continue
        if block.outcome == OUT_DONE:
            size = int(entry.current_dirs or block.done_dirs or 0)
            here = (size, size)
        elif block.pass_dirs is not None:
            here = block.pass_dirs
        else:
            here = (int(entry.baseline_done or 0), int(entry.baseline_total or entry.current_dirs or 0))
        if not here[1]:
            return 0, 0
        done, total = done + here[0], total + here[1]
    return done, total


def live_summary(story: Story, rows: Sequence[Live]) -> str:
    """`고른 계정 3개 가운데 1개 끝냄 · 1개 재는 중 · 1개 기다림`."""

    counts = Counter(row.result for row in rows)
    total = sum(count for result, count in counts.items() if result not in (OUT_SKIPPED, BY_RULE))
    failed = counts[OUT_FAILED] + counts[OUT_CUT] + counts[OUT_UNAVAILABLE]
    parts = [i18n.t("live.done", count=counts[OUT_DONE]), i18n.t("live.running", count=counts[OUT_RUNNING]),
             i18n.t("live.waiting", count=counts[QUEUED])]
    if failed:
        parts.append(i18n.t("live.failed", count=failed))
    return i18n.t("live.summary_picked" if story.picked else "live.summary", total=total, parts=" · ".join(parts))
