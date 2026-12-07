"""cron 에 우리 항목이 걸려 있는지 확인한다.

## 왜 화면에 띄우는가

야간 스캔이 안 도는 가장 흔한 이유는 **cron 에 등록이 안 된 것**이다. 그런데
그 사실은 아무 데도 드러나지 않는다 - 화면은 "최근 스캔 없음"이라고만 말하고,
사람은 프로그램이 고장 난 줄 안다. 다음 날 아침 보고서가 비어 있어야 알아채고,
그때는 이미 하룻밤을 버린 뒤다.

`crontab -l` 한 번이면 알 수 있는 것을 안 보여 줄 이유가 없다.

## 표식으로 찾는다

`setup_cron.csh` 가 각 줄 끝에 주석 표식을 붙여 둔다. 명령줄 문자열을 통째로
비교하면 파이썬 경로나 데이터 디렉터리가 조금만 달라도 못 찾으므로, 표식만
본다.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from typing import Dict, Optional

# `setup_cron.csh` 가 붙이는 표식. 여기를 고치면 저쪽도 같이 고쳐야 한다.
COLLECTOR_MARKER = "# storage_manager_vwp_v2_collector"
NIGHTLY_MARKER = "# storage_manager_vwp_v2_nightly_scan"
DAYTIME_MARKER = "# storage_manager_vwp_v2_daytime_scan"

# `crontab -l` 은 로컬 명령이라 금방 끝난다. 그래도 시간 제한을 두는 것은,
# 이 호출 하나가 멈추면 화면이 통째로 멈추기 때문이다.
TIMEOUT_SECONDS = 5.0

# 줄마다의 상태 (2026-12-07 - 화면 '스캔 일정' 카드가 줄마다 알약으로 보인다).
ON = "on"            # 걸려 있다
OFF = "off"          # 줄은 있는데 주석으로 꺼 뒀다
MISSING = "missing"  # 줄이 없다

# 화면에 줄을 늘어놓는 차례 - `CronStatus.entries` 의 열쇠.
ENTRY_MARKERS = (
    ("collector", COLLECTOR_MARKER),
    ("nightly", NIGHTLY_MARKER),
    ("daytime", DAYTIME_MARKER),
)


@dataclass
class CronEntry:
    """우리 줄 하나 - 상태, 일정(앞 다섯 칸, `0 22 * * *`), 명령(`smvwp_cli.py scan --daytime`)."""

    state: str = MISSING
    schedule: str = ""
    command: str = ""


@dataclass
class CronStatus:
    """`crontab -l` 을 읽어 본 결과.

    `available` 이 False 면 **"등록 안 됨"이 아니라 "모른다"** 이다. 둘을 섞으면
    cron 이 잘 돌고 있는데도 경고를 띄우게 된다 - 컨테이너나 권한 문제로
    `crontab` 을 못 부르는 경우가 그렇다.
    """

    available: bool = False
    collector: bool = False
    nightly: bool = False
    # 낮 스캔 줄 (`scan --daytime`) - 없어도 밤은 돈다. 업데이트 뒤 setup_cron 을 다시 돌려야 생긴다.
    daytime: bool = False
    error: Optional[str] = None
    # 줄마다 (`ENTRY_MARKERS` 의 열쇠) - 꺼 둔 줄 · 일정 · 명령까지 (2026-12-07).
    entries: Dict[str, CronEntry] = field(default_factory=dict)
    # 읽지 않은 남의 crontab - cron 을 맡은 관리자 (`for_admin`). 보기 전용 창은 자기 계정의 빈
    # crontab 을 읽어 '수집 없음 · 밤 없음' 을 경고색으로 띄웠다 (2026-12-08).
    owner: str = ""

    @property
    def both(self) -> bool:
        return self.collector and self.nightly

    def entry(self, key: str) -> CronEntry:
        return self.entries.get(key) or CronEntry()


def read_status(runner=None) -> CronStatus:
    """지금 사용자의 crontab 에 우리 항목이 있는지 본다.

    `runner` 는 시험용 주입점이다 (`subprocess.run` 과 같은 모양).
    """

    run = runner or subprocess.run
    try:
        proc = run(
            ["crontab", "-l"],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return CronStatus(error="crontab 명령이 없습니다")
    except (OSError, subprocess.SubprocessError) as exc:
        return CronStatus(error=str(exc))

    text = proc.stdout or ""
    if proc.returncode not in (0, 1):
        # 1 은 "등록된 항목 없음"이라 정상 판정에 쓴다. 그 밖의 실패는 모른다.
        return CronStatus(error=(proc.stderr or "").strip() or f"exit={proc.returncode}")

    # 주석으로 꺼 둔 줄은 등록된 것이 아니다. `#` 로 시작하는 줄은 뺀다 -
    # 우리 표식 자체가 주석이라 그냥 찾으면 꺼 둔 줄도 걸린다.
    active = [
        line for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    joined = "\n".join(active)
    entries: Dict[str, CronEntry] = {}
    for line in text.splitlines():
        for key, marker in ENTRY_MARKERS:
            if marker not in line:
                continue
            state = OFF if line.lstrip().startswith("#") else ON
            if key in entries and entries[key].state == ON:
                continue   # 걸린 줄이 꺼 둔 줄보다 앞선다
            schedule, command = _parse_line(line, marker)
            entries[key] = CronEntry(state, schedule, command)
    for key, _marker in ENTRY_MARKERS:
        entries.setdefault(key, CronEntry())
    return CronStatus(
        available=True,
        collector=COLLECTOR_MARKER in joined,
        nightly=NIGHTLY_MARKER in joined,
        daytime=DAYTIME_MARKER in joined,
        entries=entries,
    )


def for_admin(admins: str) -> CronStatus:
    """보기 전용 창 - cron 은 관리자 계정의 것이라 이 계정의 crontab 은 읽지 않는다 ('모름' 으로 그린다)."""

    return CronStatus(available=False, owner=admins)


def summary_key(status: CronStatus) -> str:
    """화면에 쓸 i18n 키. 판정을 한 곳에 모아 둔다."""

    if status.owner:
        return "cron.admin"
    if not status.available:
        return "cron.unknown"
    if status.both:
        return "cron.ok"
    if status.nightly and not status.collector:
        return "cron.collector_missing"
    if status.collector and not status.nightly:
        return "cron.nightly_missing"
    return "cron.none"


def _parse_line(line: str, marker: str) -> "tuple[str, str]":
    """crontab 한 줄의 `(일정, 명령)` - 주석으로 꺼 둔 줄도 (`#0 22 * * * ...`)."""

    body = line.replace(marker, "").strip().lstrip("#").strip()
    parts = body.split()
    if not parts:
        return "", ""
    if parts[0].startswith("@"):         # @reboot · @daily 같은 것
        schedule, rest = parts[0], parts[1:]
    else:
        schedule, rest = " ".join(parts[:5]), parts[5:]
    return schedule, _command(rest)


def _command(parts) -> str:
    """`smvwp_cli.py scan --daytime` - 파이썬 경로 · 데이터 폴더 · 로그 돌림은 뺀다."""

    for index, part in enumerate(parts):
        if part.endswith("smvwp_cli.py"):
            words = ["smvwp_cli.py"]
            for word in parts[index + 1:]:
                if word in (">>", ">", "2>&1", "--data-dir") or word.startswith(">"):
                    break
                words.append(word)
            return " ".join(words)
    return " ".join(parts)[:80]


def _hours_field(text: str):
    """시 칸 - `22` -> [22], `6-21` -> [6..21], `6,12` -> [6, 12]. 못 읽으면 None."""

    hours = []
    for piece in text.split(","):
        if piece.isdigit():
            hours.append(int(piece))
            continue
        bounds = piece.split("-")
        if len(bounds) == 2 and all(bound.isdigit() for bound in bounds):
            low, high = int(bounds[0]), int(bounds[1])
            if low > high:
                return None
            hours.extend(range(low, high + 1))
            continue
        return None
    return hours if hours and all(0 <= hour <= 23 for hour in hours) else None


def first_fire(schedule: str):
    """날마다 처음 뜨는 `(시, 분)` - `15 6-21 * * *` -> (6, 15). 날마다 꼴이 아니면 None."""

    fields_ = schedule.split()
    if len(fields_) != 5 or fields_[2:] != ["*", "*", "*"] or not fields_[0].isdigit():
        return None
    hours = _hours_field(fields_[1])
    if hours is None:
        return None
    return min(hours), int(fields_[0])


def describe_schedule(schedule: str) -> str:
    """사람 말 - `*/15 * * * *` -> '15분마다', `0 22 * * *` -> '매일 22:00',
    `15 6-21 * * *` -> '06~21시 매시 15분'. 그 밖은 일정 그대로."""

    from . import i18n

    fields_ = schedule.split()
    if len(fields_) == 5 and fields_[1:] == ["*", "*", "*", "*"] and fields_[0].startswith("*/") \
            and fields_[0][2:].isdigit():
        return i18n.t("cron.every_minutes", minutes=int(fields_[0][2:]))
    if len(fields_) == 5 and fields_[2:] == ["*", "*", "*"] and fields_[0].isdigit():
        minute = int(fields_[0])
        if fields_[1].isdigit():
            return i18n.t("cron.daily_at", time=f"{int(fields_[1]):02d}:{minute:02d}")
        bounds = fields_[1].split("-")
        if len(bounds) == 2 and all(bound.isdigit() for bound in bounds):
            return i18n.t("cron.hourly_between", start=f"{int(bounds[0]):02d}",
                          end=f"{int(bounds[1]):02d}", minute=f"{minute:02d}")
    return schedule
