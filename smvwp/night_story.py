"""요약 탭 '지난밤' - 마지막 밤 · 주말 실행이 계정마다 무엇을 했나 (Qt 없음).

2026-12-16 사용자 "요약엔 지난밤 뭘 했는지를 더 잘 보여 줬으면" · "왜 밤에 백업 계정만 도는 것 같지 - 밤엔
프로젝트를 주로 돌라고 했던 것 같은데" · "한 계정만 도는 것도 이상함". 예전 요약은 마지막 실행의 시각 · 걸린
시간 · 끝난 꼴 알약 하나였다.

읽는 것은 실행이 남긴 줄 (`scan_store.run_accounts` - 차례 · 몫 · 갈래 · 까닭 · 시작 · 끝 · 그사이 잰 폴더) 과
안전장치 기록 (`loadguard.read_events` 의 그 실행 것). 화면(`gui.visuals.RunTimeline`)은 갈래마다 한 줄,
시간을 가로로 그린다 - 프로젝트 몫이 언제 끝나고 백업이 언제부터 돌았는지, 갈래가 몇 개였는지가 한눈에.

- '앞당긴 백업' - 밤인데 백업 계정이 첫 몫에 섰다 (`scan_order.deferred` 의 예외: 상한을 넘겨 못 본 것).
- '못 미침' - 차례만 깔리고 시작 못 한 계정 (그 밤이 끝났다).
- '끊김' - 시작했는데 끝 기록이 없다 (실행이 끝났는데도). 프로세스가 죽었다.
- 이 표가 생기기 전 실행이면 `journaled=False` - 화면은 '다음 스캔부터' 라고 말한다.

2026-12-18 사용자 "계정별로 몇 % 돌았는지 · 하루 만에 몇 % · 이 정도면 한 바퀴에 밤 몇 번 · 왜 끝 기록이
없는지 · 차례 전에 끝난 이유는" · "22시부터 07시까지 시간대별로 무슨 계정을 얼마나 했는지". 그래서
- 계정마다 그 실행의 시간대별 양 (`Block.hours` - 체크포인트의 `scanned_at` 으로, 끝 기록이 없어도 보인다),
- 결과의 까닭 (`Block.why` - 밤 기록의 `note` 와 실행의 끝, 같은 갈래 앞 계정으로 푼다),
- 시간을 어디에 썼나 (걷기 · DB 넣기 · 잠김 쉼 · 이름 목록 - `run_accounts.Clock`).

2026-12-24 사용자 "마지막 완료일이 전부 다 오래되었음 · 평일 밤 7x16 인데 너무 안 돌아". 그래서 건 세기 그대로 돈
시간이 얼마인지를 안전장치 기록에서 센다 (`loadguard.usage`) - 그 실행 하나(`Story.usage`)와 지난 이레의 밤 · 주말
합(`Story.week`). 예전 판의 밤들도 그 기록에 있어, 판을 올린 바로 그날 까닭이 보인다.

2026-12-31 사용자 "파일이 몇 개고 분당 몇 개의 파일을 현재 어느 세기로 그 정도 속도가 나오는지, 기대되는 속도로 읽었는지도".
계정마다 `Block.speed` (`read_speed`) - 파일 수는 끝 줄에서, 재는 중이면 스캔이 진행 판에 싣는 것(`scan_now`)에서, 파일
수를 적지 않던 옛 줄이면 그 실행이 남긴 결과 줄에서 센다 (`_add_speed`).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from . import first_pass, loadguard, loadtest, pass_time, read_speed, scan_order, scan_store, scan_window
from .scan_store import run_accounts as journal

MODE_DAY = "day"
MODE_NIGHT = "night"
MODE_WEEKEND = "weekend"
NIGHT_MODES = (MODE_NIGHT, MODE_WEEKEND)
# 마지막 밤 실행을 찾을 때 최근 몇 실행까지 보나 (낮 실행이 여럿 끼어도)
LOOK_BACK_RUNS = 30

# 화면이 쓰는 결과 이름 - 줄의 상태에 실행의 끝을 더해 가른다 (`Block.outcome`)
OUT_DONE = "done"            # 그 바퀴를 끝냄
OUT_CARRY = "carry"          # 아침 · 멈춤으로 멈춤 - 다음 실행이 잇는다
OUT_NOT_REACHED = "not_reached"  # 차례만 - 시작 못 함
OUT_UNAVAILABLE = "unavailable"  # 계정 경로를 못 봄
OUT_FAILED = "failed"        # 오류로 끝
OUT_SKIPPED = "skipped"      # 이 밤에 이미 끝냄
OUT_CUT = "cut"              # 시작했는데 끝 기록이 없다 (실행은 끝났다)
OUT_RUNNING = "running"      # 지금 도는 중
# 화면에서만 가르는 결과 이름 (`Block.result`).
RESULT_NOT_OPENED = "not_opened"
RESULT_NO_ROOTS = "no_roots"
OUTCOMES = (OUT_DONE, OUT_CARRY, OUT_RUNNING, OUT_NOT_REACHED, OUT_UNAVAILABLE, OUT_FAILED, OUT_CUT, OUT_SKIPPED)


@dataclass
class Block:
    """계정 하나가 그 실행에서 한 일."""

    account_id: str
    name: str
    share: str
    reason: str
    deferred: bool
    phase: int
    lane: int
    volume: str
    status: str
    started: Optional[datetime] = None    # 현지 시각
    ended: Optional[datetime] = None
    done_dirs: Optional[int] = None
    failed_dirs: Optional[int] = None
    partial_dirs: Optional[int] = None
    left_dirs: Optional[int] = None
    outcome: str = OUT_NOT_REACHED
    position: int = 0
    note: str = ""                       # 밤 기록의 까닭 코드 (`run_accounts.NOTE_*`)
    note_detail: str = ""
    items: Optional[int] = None          # 걸은 파일 + 폴더
    files: Optional[int] = None          # 걸은 파일 (모르면 None - 옛 줄 · `du`)
    kept_files: Optional[int] = None     # 그 가운데 폴더 기억에서 꺼낸 것
    measured_files: Optional[int] = None  # 그 가운데 결과가 된 것
    walk_seconds: Optional[float] = None
    save_seconds: Optional[float] = None
    wait_seconds: Optional[float] = None
    held_seconds: Optional[float] = None  # 안전장치로 선 시간 - None 이면 걸은 시간에 들어 있다 (옛 줄)
    index_seconds: Optional[float] = None
    speed: Optional["read_speed.Speed"] = None   # 얼마나 빨리 읽었나 (시작하지 않았으면 None)
    # 그 실행에서 시간마다 끝낸 폴더 `[(현지 시각의 정시, 폴더, KB)]`
    hours: List[Tuple[datetime, int, int]] = field(default_factory=list)
    # 그 실행에서 시간마다 결과에 넣은 파일 `[(정시, 파일, KB)]` - 끊긴 폴더의 끝난 조각까지 (`scan_store.unit_files`)
    hour_files: List[Tuple[datetime, int, int]] = field(default_factory=list)
    # 그 파일 가운데 바뀌지 않은 폴더라 다시 읽지 않은 것 `[(정시, 파일 또는 모르면 None)]` - 백업 계정만 (`hour_reads`)
    hour_kept: List[Tuple[datetime, Optional[int]]] = field(default_factory=list)
    # 결과의 까닭 `(열쇠, 값)` - 화면 글 `night.why.<열쇠>` (`explain`)
    why: Tuple[str, Dict[str, str]] = ("", {})
    # 지금 재는 계정이면 이번 바퀴의 `(잰 폴더, 잴 폴더)` · 지금까지 든 시간 · 남은 시간 (초, `live` 만 채운다)
    pass_dirs: Optional[Tuple[int, int]] = None
    pass_spent: float = 0.0
    pass_left: Optional[float] = None
    pass_first: bool = False           # 첫 바퀴다 - 남은 시간은 어림이다 (`first_pass`)

    @property
    def tonight_dirs(self) -> int:
        """그 실행에서 끝낸 폴더 - 시간대별 합 (끝 기록이 없어도)."""

        return sum(dirs for _hour, dirs, _kb in self.hours)

    @property
    def tonight_kb(self) -> int:
        return sum(kb for _hour, _dirs, kb in self.hours)

    @property
    def tonight_files(self) -> int:
        """이 실행이 결과에 넣은 파일 (시간대별 합)."""

        return sum(files for _hour, files, _kb in self.hour_files)

    def hour_reads(self) -> List[Tuple[datetime, Optional[int], int, int]]:
        """시간마다 정말로 읽은 파일 `[(정시, 읽은 파일 또는 모르면 None, 센 파일, KB)]`.

        백업 계정은 바뀌지 않은 폴더의 파일을 기억에서 꺼내 센다 - 그것까지 '읽은 파일' 이라 하면 한 시간에 4억 개를 읽은
        계정이 된다 (2026-12-31 실기). 몇 개를 꺼냈는지 남기지 않던 판이 잰 시간은 모른다."""

        kept = dict(self.hour_kept)
        out = []
        for hour, files, kb in self.hour_files:
            aside = kept.get(hour) if self.backup else 0
            out.append((hour, None if aside is None else files - aside, files, kb))
        return out

    def time_split(self) -> List[Tuple[str, float]]:
        """`[(걷기|안전장치로 섬|넣기|쉼|이름|그밖, 초)]` - 계정이 시작해서 끝나기까지 + 이름 목록. 모르면 빈 것."""

        total = self.seconds
        if total is None or self.walk_seconds is None:
            return []
        walk = float(self.walk_seconds or 0)
        wait = float(self.wait_seconds or 0)
        save = max(0.0, float(self.save_seconds or 0) - wait)
        held = float(self.held_seconds or 0)
        other = max(0.0, total - walk - held - save - wait)
        return [(SPLIT_WALK, walk), (SPLIT_HELD, held), (SPLIT_SAVE, save), (SPLIT_WAIT, wait),
                (SPLIT_INDEX, float(self.index_seconds or 0)), (SPLIT_OTHER, other)]

    @property
    def backup(self) -> bool:
        return self.share == journal.SHARE_BACKUP

    @property
    def result(self) -> str:
        """화면의 결과 이름 (`night.result.<이름>`) - 규칙이 열지 않은 백업은 '차례 전에 끝남' 이 아니고, 담기는 위치가 없어
        안 잰 것은 '이미 끝냄' 이 아니다 (2026-12-29 사용자 "차례 전에 끝났다고 하는데 막상 프로젝트는 다 돌고 난 뒤였음")."""

        if self.outcome == OUT_NOT_REACHED and self.note in (journal.NOTE_BACKUP_DAY, journal.NOTE_PROJECTS_FIRST):
            return RESULT_NOT_OPENED
        if self.outcome == OUT_SKIPPED and self.note == journal.NOTE_NO_ROOTS:
            return RESULT_NO_ROOTS
        return self.outcome

    @property
    def seconds(self) -> Optional[float]:
        if self.started is None or self.ended is None:
            return None
        return max(0.0, (self.ended - self.started).total_seconds())

    @property
    def unread(self) -> int:
        """그 실행에서 못 잰 폴더 + 일부만 읽은 폴더."""

        return int(self.failed_dirs or 0) + int(self.partial_dirs or 0)


SPLIT_WALK = "walk"
SPLIT_HELD = "held"
SPLIT_SAVE = "save"
SPLIT_WAIT = "wait"
SPLIT_INDEX = "index"
SPLIT_OTHER = "other"
SPLITS = (SPLIT_WALK, SPLIT_HELD, SPLIT_SAVE, SPLIT_WAIT, SPLIT_INDEX, SPLIT_OTHER)


@dataclass
class Story:
    run_id: str
    mode: str
    status: str
    started: Optional[datetime]
    ended: Optional[datetime]           # 도는 중이면 None
    parallel: int = 1
    blocks: List[Block] = field(default_factory=list)
    holds: List[datetime] = field(default_factory=list)   # 안전장치가 멈춘 때
    downs: int = 0
    lowest: str = ""
    top: str = ""
    now: Optional[datetime] = None       # 읽은 때 (현지) - 도는 중인 칸의 끝
    usage: Optional[object] = None       # 이 실행이 세기마다 돈 시간 (`loadguard.Usage`)
    week: Optional[object] = None        # 지난 이레의 밤 · 주말 실행 합 (없으면 None)
    triggered_by: str = ""               # cron · daytime · gui · terminal
    end_code: str = ""                   # 왜 끝났나 (`scan_store.runs.END_*`, 판 .24.2 전의 실행은 빈 글)
    end_detail: str = ""
    picked: int = 0                      # 사람이 골라 돌린 실행이면 고른 계정 수
    dead: bool = False                   # 끝을 적지 못하고 끊겼다 (`ended` 는 마지막 흔적)

    @property
    def slowed(self) -> bool:
        """안전장치 때문에 건 세기로 돈 시간이 절반에 못 미쳤나."""

        return self.usage is not None and self.usage.total > 0 and self.usage.full_share < 0.5

    @property
    def journaled(self) -> bool:
        return bool(self.blocks)

    def only(self, account_id: str) -> "Story":
        """그 계정의 칸만 남긴 이야기 (요약 쪽은 고른 계정 하나 - 2026-12-17). 실행의 때 · 안전장치는 그대로."""

        from dataclasses import replace

        return replace(self, blocks=[block for block in self.blocks if block.account_id == account_id])

    @property
    def running(self) -> bool:
        return self.ended is None

    def placed(self) -> List[Tuple[int, "Block"]]:
        """시작한 계정을 겹치지 않게 줄에 놓는다 `[(줄, 계정), ...]` - 줄 수가 곧 함께 돈 계정 수의 최대.

        갈래(볼륨 묶음) 번호를 그대로 줄로 쓰면 묶음이 동시 상한보다 많을 때 줄이 늘어 '여럿이 함께 돈'
        것처럼 보인다. 실제로 겹친 시간만 따로 줄을 쓴다."""

        horizon = self.ended or self.now
        ends: List[datetime] = []
        out: List[Tuple[int, Block]] = []
        started = sorted((block for block in self.blocks if block.started is not None),
                         key=lambda block: block.started)
        for block in started:
            end = block.ended or horizon or block.started
            for row, last in enumerate(ends):
                if last <= block.started:
                    ends[row] = max(end, block.started)
                    out.append((row, block))
                    break
            else:
                ends.append(max(end, block.started))
                out.append((len(ends) - 1, block))
        return out

    @property
    def lanes(self) -> int:
        """함께 돈 계정 수의 최대 (아무것도 안 돌았으면 1)."""

        return max([row for row, _block in self.placed()], default=0) + 1

    def hour_axis(self, end_hour: int = 7) -> List[datetime]:
        """시간대별 표의 칸 (현지 정시) - 실행이 시작한 시부터 끝난 시까지. 도는 중인 밤이면 시간창이
        끝나는 `end_hour` 시까지 (남은 시간이 빈 칸으로 보이게). 실행이 없으면 일한 시간만."""

        hours = sorted({hour for block in self.blocks for hour, _count, _kb in (*block.hours, *block.hour_files)})
        if self.started is None:
            return hours
        opens = _floor(self.started)
        last = self.ended or self.now or self.started
        closes = _floor(last)
        if last - closes > timedelta(minutes=5):
            closes += timedelta(hours=1)
        if self.running and self.mode != MODE_DAY:
            morning = closes.replace(hour=end_hour)
            if morning < closes:
                morning += timedelta(days=1)
            closes = max(closes, morning)
        if hours:
            opens = min(opens, hours[0])
            closes = max(closes, hours[-1] + timedelta(hours=1))
        out = []
        at = opens
        while at < closes and len(out) < MAX_HOURS:
            out.append(at)
            at += timedelta(hours=1)
        return out

    def counts(self) -> Dict[str, int]:
        """결과마다 계정 수 - 화면의 이름으로 (`Block.result`)."""

        return dict(Counter(block.result for block in self.blocks))

    def shares(self) -> Dict[str, int]:
        """몫마다 계정 수 (건너뛴 것은 빼고)."""

        return dict(Counter(block.share for block in self.blocks if block.outcome != OUT_SKIPPED))

    @property
    def pulled_backups(self) -> List[Block]:
        """밤인데 첫 몫에 선 백업 - 상한을 넘겨 못 본 것이라 프로젝트와 같이 돌았다."""

        if self.mode not in NIGHT_MODES:
            return []
        return [block for block in self.blocks
                if block.backup and block.phase == 0 and block.outcome != OUT_SKIPPED]

    @property
    def later_from(self) -> Optional[datetime]:
        """뒤 몫(밤이면 백업)이 처음 시작한 때 - 첫 몫에서 갈래가 하나 빈 때다 (판 .29.5 까지는 첫 몫이 다 끝난 때)."""

        times = [block.started for block in self.blocks if block.phase == 1 and block.started is not None]
        return min(times) if times else None


# 시간대별 표가 칸으로 보일 시간의 상한 (주말은 금 22시 ~ 월 06시 - 그때는 앞쪽부터 이만큼)
MAX_HOURS = 60


def _floor(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def _local(stamp) -> Optional[datetime]:
    return scan_window.local_time_of(stamp) if stamp else None


def _mode_of(run) -> str:
    mode = run["mode"] if "mode" in run.keys() else None
    if mode:
        return str(mode)
    if str(run["triggered_by"] or "") == "daytime":
        return MODE_DAY
    return MODE_WEEKEND if run["weekend_night"] else MODE_NIGHT


def _outcome(status: str, run_running: bool, note: str = "") -> str:
    if status == journal.DONE:
        return OUT_DONE
    if status == journal.INTERRUPTED:
        return OUT_CARRY
    if status == journal.UNAVAILABLE:
        return OUT_UNAVAILABLE
    if status == journal.FAILED:
        return OUT_FAILED
    if status == journal.SKIPPED:
        return OUT_SKIPPED
    if status == journal.RUNNING:
        # 갈래가 죽었거나 끝을 못 적은 줄은 실행이 아직 돌아도 끊긴 것이다 (`nightly_scan._lane_died`)
        if note in (journal.NOTE_LANE_DIED, journal.NOTE_NO_END):
            return OUT_CUT
        return OUT_RUNNING if run_running else OUT_CUT
    return OUT_NOT_REACHED


def _tell(conn, run, live: bool) -> Story:
    """실행 하나의 이야기 - 실행 줄과 계정 줄만 (시간대별 · 안전장치 · 까닭은 부르는 쪽이 붙인다).

    `live` 가 아닌데 끝이 비었으면 끊긴 실행이다 - 끝 시각은 마지막 흔적으로 (`scan_store.last_sign`)."""

    rows = journal.rows(conn, run["run_id"])
    ended = run["ended_at"]
    dead = not ended and not live
    if dead:
        ended = scan_store.last_sign(conn, run["run_id"]) or run["started_at"]
    end_code, end_detail = journal.split_note(_column(run, "end_note"))
    story = Story(
        now=datetime.now(), run_id=str(run["run_id"]), mode=_mode_of(run), status=str(run["status"] or ""),
        started=_local(run["started_at"]), ended=_local(ended),
        parallel=int(_column(run, "parallel_accounts") or 1), triggered_by=str(run["triggered_by"] or ""),
        end_code=end_code or (scan_store.runs.END_KILLED if dead else ""), end_detail=end_detail,
        picked=int(_column(run, "picked") or 0), dead=dead or end_code == scan_store.runs.END_KILLED)
    for position, row in enumerate(rows):
        keys = row.keys()
        code, detail = journal.split_note(row["note"] if "note" in keys else None)
        story.blocks.append(Block(
            account_id=row["account_id"], name=row["account_name"], share=row["share"],
            reason=row["reason"], deferred=bool(row["deferred"]), phase=int(row["phase"] or 0),
            lane=int(row["lane"] or 0), volume=row["volume"] or "", status=row["status"],
            started=_local(row["started_at"]), ended=_local(row["ended_at"]),
            done_dirs=row["done_dirs"], failed_dirs=row["failed_dirs"], partial_dirs=row["partial_dirs"],
            left_dirs=row["left_dirs"], outcome=_outcome(row["status"], story.running, code),
            position=position, note=code, note_detail=detail,
            **{name: _column(row, name) for name in (
                "items", "files", "kept_files", "measured_files", "walk_seconds", "save_seconds", "wait_seconds",
                "held_seconds", "index_seconds")},
        ))
    return story


def pick_run(conn, look_back: int = LOOK_BACK_RUNS):
    """'지난밤' 으로 보일 실행 - 가장 최근의 밤 · 주말 실행. 없으면 가장 최근 실행 (없으면 None)."""

    runs = scan_store.last_runs(conn, look_back)
    for run in runs:
        if _mode_of(run) in NIGHT_MODES:
            return run
    return runs[0] if runs else None


def load(data_dir: Path, guard_events: Optional[list] = None, live_run_id: Optional[str] = None) -> Optional[Story]:
    """마지막 밤 실행의 이야기. 실행이 하나도 없으면 None. `guard_events` 를 안 주면 기록에서 읽는다. `live_run_id` 는
    지금 잠금을 쥔 실행 (없으면 빈 글) - 끝이 비었는데 그것이 아니면 끊긴 실행이다. None 이면 줄만 믿는다."""

    with scan_store.session(Path(data_dir)) as conn:
        run = pick_run(conn)
        if run is None:
            return None
        story = _tell(conn, run, live_run_id is None or live_run_id == str(run["run_id"]))
        rows = journal.rows(conn, run["run_id"])
        nights = [row for row in scan_store.recent_runs(conn, WEEK_DAYS) if _mode_of(row) in NIGHT_MODES]
    units = _add_hours(data_dir, story, rows)
    if guard_events is None:
        guard_events = _events(data_dir, WEEK_DAYS + 1.0)
    _add_speed(data_dir, story, run, rows, guard_events, loadtest.load_all(data_dir),
               lambda account_id, _since, _until: units.get(account_id, ()))
    _add_guard(story, guard_events)
    _add_usage(story, nights, guard_events)
    explain(story)
    return story


# '최근 이레' 가 읽는 날 수 (이레 전의 밤이 온전히 들게 하루 더) 와 실행 수의 상한 - 낮 스캔은 멈췄다 다시 뜰 때마다
# 한 줄이다.
HISTORY_DAYS = 8.0
HISTORY_RUNS = 60
# 끝난 실행의 이야기는 다시 바뀌지 않는다 - `(자료 폴더, 실행) -> (끝난 줄, 이야기)`. 도는 동안 1분마다 다시 읽을 때 도는
# 실행만 DB 에서 (스캔 DB 를 오래 붙잡지 않게).
_TOLD: Dict = {}


def history(data_dir: Path, days: float = HISTORY_DAYS, guard_events: Optional[list] = None,
            live_run_id: str = "") -> List[Story]:
    """최근 며칠의 실행 모두 (밤 · 낮 · 손으로 연 것), 새것부터 - 계정마다의 결과와 까닭까지 (`run_history` 가 쓴다).

    시간대별 양은 읽지 않는다 (체크포인트 표를 훑는 것이라 실행 수만큼은 무겁다)."""

    if not scan_store.db_path(Path(data_dir)).exists():
        return []
    if guard_events is None:
        guard_events = _events(data_dir, days + 1.0)
    tests, tested = loadtest.load_all(data_dir), loadtest.stamp(data_dir)
    events: Dict[str, list] = {}
    for event in guard_events:
        events.setdefault(str(event.get("run_id") or ""), []).append(event)
    stories, told = [], {}
    units: Dict[str, list] = {}           # 계정 -> 남은 바퀴들의 결과 줄 (옛 줄의 실행이 여럿이어도 한 번만 읽는다)
    with scan_store.session(Path(data_dir)) as conn:
        def unit_files(account_id: str, since: str, until: Optional[str]) -> list:
            if account_id not in units:
                units[account_id] = scan_store.unit_files(conn, account_id, "")
            return [row for row in units[account_id] if row[0] >= since and (until is None or row[0] <= until)]

        for run in scan_store.recent_runs(conn, days)[:HISTORY_RUNS]:
            live, mine = str(run["run_id"]) == live_run_id, events.get(str(run["run_id"]), [])
            key, ended = (str(data_dir), str(run["run_id"])), (run["ended_at"], run["status"], len(mine), tested)
            story = _TOLD[key][1] if run["ended_at"] and _TOLD.get(key, (None,))[0] == ended else None
            if story is None:
                story = _tell(conn, run, live)
                if not story.end_code and story.status in ("error", "stopped"):
                    story.end_code, story.end_detail = _old_end(conn, data_dir, story)
                _add_speed(data_dir, story, run, journal.rows(conn, run["run_id"]), mine, tests, unit_files)
                _add_guard(story, mine)
                story.usage = _run_usage(run, mine, running=live)
                explain(story)
            if run["ended_at"]:
                told[key] = (ended, story)
            stories.append(story)
    join_passes(stories)
    read_speed.compare(stories)
    for key in [key for key in list(_TOLD) if key[0] == str(data_dir) and key not in told]:
        _TOLD.pop(key, None)      # 창의 상태 작업자와 이 창에서 연 스캔이 함께 부를 수 있다
    _TOLD.update(told)
    return stories


def _old_end(conn, data_dir: Path, story: Story) -> Tuple[str, str]:
    """왜 끝났는지를 남기지 않은 옛 실행 (판 .24.2 전) - 다른 기록에서 (`old_ends`). 못 찾으면 빈 것."""

    from . import old_ends

    try:
        return old_ends.find(conn, Path(data_dir), story.run_id, story.status, story.ended)
    except Exception:  # 덤이다 - 못 찾아도 이야기는 선다
        import logging

        logging.getLogger(__name__).debug("옛 실행이 끝난 까닭을 찾지 못했습니다", exc_info=True)
        return "", ""


# 마지막으로 끝낸 바퀴의 폴더마다 든 시간 `{(자료 폴더, 계정): (세대, pass_time.PassTime)}` - 바뀌지 않는 값이다.
_PASSES: Dict = {}


def live(data_dir: Path, run_id: str, budget: float = pass_time.DEFAULT_BUDGET) -> Optional[Story]:
    """지금 도는 실행 하나 - 계정마다 어디까지 왔나 (몇 초마다 읽으므로 줄과 그 실행의 안전장치 기록만). `budget` 은
    폴더 하나의 예산 (설정 `detail_task_timeout_seconds`)."""

    if not run_id:
        return None
    with scan_store.session(Path(data_dir)) as conn:
        run = scan_store.run_by_id(conn, run_id)
        if run is None:
            return None
        story, rows = _tell(conn, run, True), journal.rows(conn, run_id)
        for block, row in zip(story.blocks, rows):
            if block.outcome == OUT_RUNNING:      # 끝 줄이 아직 없다 - 지금까지 잰 폴더를 센다
                block.done_dirs = sum(dirs for _hour, dirs, _kb in journal.hourly(
                    conn, block.account_id, row["started_at"]))
                state = scan_store.get_account_state(conn, block.account_id)
                counts = scan_store.checkpoint_progress(
                    conn, block.account_id, scan_store.BASELINE, state.working_generation)
                whole = counts["total"] - counts["split"]       # 쪼갠 폴더는 그 조각들이 대신한다
                if whole > 0:
                    block.pass_dirs = (counts["done"] + counts["error"], whole)
                    _add_left(conn, data_dir, block, state, budget)
        _add_speed(data_dir, story, run, rows, _events(data_dir, HISTORY_DAYS, run_id), loadtest.load_all(data_dir),
                   lambda account_id, since, until: scan_store.unit_files(conn, account_id, since, until))
    explain(story)
    return story


def _add_left(conn, data_dir: Path, block: Block, state, budget: float) -> None:
    """이번 바퀴에 지금까지 든 시간과 남은 시간 - 남은 폴더들에 지난 바퀴에 든 시간으로 (`pass_time`)."""

    key, last = (str(data_dir), block.account_id), state.last_completed_generation
    if last and _PASSES.get(key, (None,))[0] != last:
        _PASSES[key] = (last, pass_time.measure(
            scan_store.finish_times(conn, block.account_id, scan_store.BASELINE, last), budget))
    so_far = pass_time.measure(
        scan_store.finish_times(conn, block.account_id, scan_store.BASELINE, state.working_generation), budget)
    block.pass_spent = so_far.seconds
    pending = scan_store.pending_paths(conn, block.account_id, scan_store.BASELINE, state.working_generation)
    block.pass_first = not last
    if last:
        block.pass_left = pass_time.left_seconds(_PASSES[key][1], pending, so_far)
    else:
        block.pass_left = first_pass.left_seconds(
            conn, data_dir, block.account_id, state.working_generation, pending, so_far)


def join_passes(stories: Sequence[Story]) -> None:
    """이어서 끝낸 계정에 그 **바퀴 전체** 를 붙인다 (`stories` 는 새것부터, `history`).

    2026-12-24 사용자 "수십 테라바이트의 프로젝트 계정이 1분 완료라는 게 이해가 안 됨" - 앞 밤들에 거의 다 재고 마지막 몇
    폴더만 이 밤에 끝낸 계정은 '끝냄 · 1분' 이었다. 이제 이 바퀴를 몇 번에 나눠 모두 얼마 걸렸는지 말한다."""

    from .formatting import length_text

    passes: Dict[str, List[float]] = {}         # 계정 -> 하는 중인 바퀴에 실행마다 든 시간
    midway: Dict[str, bool] = {}                # 그 바퀴가 여기 든 실행들보다 앞에서 시작했나
    for story in reversed(stories):
        for block in story.blocks:
            end = block.ended or story.ended
            if block.started is None or end is None:
                continue
            if block.account_id not in passes:
                passes[block.account_id] = []
                midway[block.account_id] = block.reason == scan_order.REASON_RESUME
            spans = passes[block.account_id]
            spans.append(max(0.0, (end - block.started).total_seconds()))
            if block.outcome != OUT_DONE:
                continue
            if len(spans) > 1 or midway[block.account_id]:
                block.why = (WHY_JOINED_LEAST if midway[block.account_id] else WHY_JOINED,
                             {"parts": str(len(spans)), "total": length_text(sum(spans))})
            del passes[block.account_id]


def share_passes(night: Optional[Story], stories: Sequence[Story]) -> None:
    """요약 '지난밤' 에도 같은 말 (`join_passes` · `read_speed.compare`) - 따로 읽은 이야기라 같은 실행에서 옮긴다."""

    read_speed.compare([night], stories)
    told = next((story for story in stories if night is not None and story.run_id == night.run_id), None)
    if told is None:
        return
    joined = {block.account_id: block.why for block in told.blocks if block.why[0] in WHY_JOINED_KINDS}
    for block in night.blocks:
        if block.outcome == OUT_DONE and block.account_id in joined:
            block.why = joined[block.account_id]


# '세기마다 돈 시간' 을 며칠 치 더하나.
WEEK_DAYS = 7


def _add_usage(story: Story, nights, events) -> None:
    """건 세기로 얼마나 돌았나 - 이 실행과, 지난 이레의 밤 · 주말 실행 합 (`loadguard.usage`)."""

    week = loadguard.Usage()
    for run in reversed(nights):      # 오래된 것부터 - 합의 '건 세기' 는 마지막 밤의 것
        used = _run_usage(run, events, running=story.running and str(run["run_id"]) == story.run_id)
        if used is None:
            continue
        week.add(used)
        if str(run["run_id"]) == story.run_id:
            story.usage = used
    story.week = week if week.total > 0 else None


def _run_usage(run, events, running: bool):
    """실행 하나가 세기마다 돈 시간. 끝을 못 남긴 옛 실행이면 None (언제까지 돌았는지 모른다)."""

    started, ended = _local(run["started_at"]), _local(run["ended_at"])
    if started is None or (ended is None and not running):
        return None
    return loadguard.usage(events or (), str(run["run_id"]), started.astimezone(),
                           (ended or datetime.now()).astimezone(), top=_run_top(run))


def _run_top(run) -> str:
    """실행이 처음 건 세기 - 적지 않던 옛 실행이면 빈 글."""

    threads = _column(run, "walk_threads")
    return loadguard.label((int(run["parallel_accounts"] or 1), int(threads))) if threads else ""


def _events(data_dir: Path, days: float, run_id: str = "") -> list:
    try:
        return loadguard.read_events(Path(data_dir), days=days, run_id=run_id)
    except Exception:  # 안전장치 기록을 못 읽어도 이야기는 선다
        return []


def _add_speed(data_dir: Path, story: Story, run, rows, events, tests, unit_files) -> None:
    """계정마다 얼마나 빨리 읽었나 (`read_speed`). `unit_files(계정, 부터, 까지)` 는 끝 줄에 파일 수가 없을 때 셀 결과 줄."""

    reading = _reading_now(data_dir, story)
    found = {}
    for block, row in zip(story.blocks, rows):
        if block.started is None:
            continue
        told = reading.get(block.account_id) if block.outcome == OUT_RUNNING else None
        if told:
            block.files, block.kept_files, block.measured_files = told["files"], told["kept"], told.get("measured")
            block.items, block.walk_seconds, block.held_seconds = told["items"], told["walk"], told["held"]
        elif block.files is None:
            counted = [(when, files) for when, files, _kb, _kept in unit_files(
                block.account_id, row["started_at"], _until(row, story)) if files is not None]
            if counted:
                found[block.account_id] = read_speed.Found(sum(files for _when, files in counted),
                                                           _local(counted[-1][0]))
    read_speed.add(story, events, tests, top=_run_top(run), found=found)


def _until(row, story: Story) -> Optional[str]:
    """그 줄의 끝 (UTC ISO) - 끝을 못 적고 끊겼으면 실행의 끝 (그 뒤 실행이 한 것까지 세지 않게), 도는 중이면 None."""

    if row["ended_at"] or story.ended is None:
        return row["ended_at"]
    return story.ended.astimezone(timezone.utc).isoformat()


def _reading_now(data_dir: Path, story: Story) -> Dict[str, dict]:
    """재는 중인 계정이 여기까지 읽은 것 - 스캔 프로세스들이 진행 판에 싣는다 (`scan_now`)."""

    from . import scan_now

    if not any(block.outcome == OUT_RUNNING for block in story.blocks):
        return {}
    now = scan_now.read(Path(data_dir))
    return now.reading if now is not None and now.run_id == story.run_id else {}


def week_usage(data_dir: Path, events) -> Optional[object]:
    """지난 이레의 밤 · 주말 실행이 세기마다 돈 시간의 합 (`loadguard.Usage`, 없으면 None) - 오류 보고가 쓴다."""

    from . import scan_lock

    if not scan_store.db_path(Path(data_dir)).exists():
        return None
    with scan_store.session(Path(data_dir)) as conn:
        nights = [row for row in scan_store.recent_runs(conn, WEEK_DAYS) if _mode_of(row) in NIGHT_MODES]
    # 끝이 빈 실행은 지금 잠금을 쥔 것만 도는 중이다 - 끊긴 것은 언제까지 돌았는지 몰라 세지 않는다
    holder = scan_lock.read_lock(Path(data_dir)) if scan_lock.is_locked(Path(data_dir)) else None
    week = loadguard.Usage()
    for run in reversed(nights):
        used = _run_usage(run, events, running=holder is not None and holder.run_id == str(run["run_id"]))
        if used is not None:
            week.add(used)
    return week if week.total > 0 else None


@dataclass
class Pace:
    """계정 하나의 한 바퀴에 밤이 몇 번 드나 (현황 '지난밤 - 계정마다' 의 '이 바퀴' · '한 바퀴' 칸).

    **그 밤에 재던 바퀴**의 것이다. 그 바퀴를 끝냈으면 다음 바퀴로 넘어갔어도 100% 다 - 예전에는 지금 바퀴의 진행(0%)을
    보여, 밤마다 다 끝내는 계정이 `0% · 이 밤 +1%` 였다 (2026-12-31 실기).

    지난 바퀴를 재는 데 **실제로 든 시간**으로 낸다 (`pass_time`). 예전에는 이 밤에 잰 폴더 수의 빠르기로 냈다 - 이 밤에
    작은 폴더만 쟀으면 하룻밤, 큰 폴더 몇 개만 쟀으면 일흔 밤이 나왔다."""

    total: int                 # 한 바퀴에 잴 폴더
    done: int                  # 그 바퀴에 잰 폴더 (이 밤 것 포함)
    tonight: int               # 이 밤에 잰 폴더
    worked_hours: float        # 이 밤에 그 계정을 잰 시간
    night_hours: float         # 밤 시간창의 길이
    full_seconds: float = 0.0  # 한 바퀴에 드는 시간 (모르면 0)
    left_seconds: float = 0.0  # 그 바퀴에 남은 시간
    share: float = 0.0         # 그 바퀴를 얼마나 왔나 (0 ~ 1)
    whole: bool = False        # 그 바퀴를 처음부터 끝까지 이 밤에 쟀다

    def _nights(self, seconds: float) -> int:
        return -(-int(round(seconds)) // max(1, int(self.night_hours * 3600)))

    @property
    def nights_per_pass(self) -> Optional[int]:
        """밤 내내 그 계정만 잰다면 한 바퀴에 밤 몇 번. 모르면 None."""

        return max(1, self._nights(self.full_seconds)) if self.full_seconds > 0 and self.night_hours > 0 else None

    @property
    def nights_left(self) -> Optional[int]:
        if self.nights_per_pass is None:
            return None
        return self._nights(self.left_seconds)

    @property
    def tonight_fraction(self) -> float:
        """그 바퀴 가운데 이 밤에 잰 몫. 앞 밤들에 잰 것이 있으면 이 밤에 아무리 오래 걸렸어도 다는 아니다."""

        if self.whole:
            return self.share
        if self.full_seconds > 0:
            part = self.worked_hours * 3600 / self.full_seconds
        else:
            part = self.tonight / self.total if self.total else 0.0
        return min(self.share, part, NOT_ALL)


# 앞 밤들에 잰 것이 있는 바퀴에서 이 밤의 몫은 이보다 크지 않다.
NOT_ALL = 0.99


def pace(block: Block, total: int, done: int, night_hours: float, now: Optional[datetime] = None,
         full_seconds: float = 0.0, left_seconds: float = 0.0, share: Optional[float] = None,
         last_completed_at: Optional[datetime] = None) -> Optional[Pace]:
    """`block` 의 계정이 한 바퀴에 밤이 몇 번 드나. 이 밤에 못 돌았으면 None. `full_seconds` 는 지난 바퀴에 실제로 든
    시간 (모르면 0), `share` · `left_seconds` 는 재다 만 바퀴를 얼마나 왔고 얼마나 남았나 (`share` 가 없으면 폴더 수로).

    그 밤에 끝냈거나 그 뒤의 실행이 마저 끝냈으면(`last_completed_at`) 그 바퀴는 다 돈 것이다."""

    if block.started is None:
        return None
    seconds = block.seconds
    if seconds is None:
        seconds = max(0.0, ((now or datetime.now()) - block.started).total_seconds())
    total = max(int(total or 0), int(done or 0))
    finished = block.outcome == OUT_DONE or (last_completed_at is not None and last_completed_at >= block.started)
    if finished:
        done, share, left_seconds = total, 1.0, 0.0
    elif share is None:
        share = min(1.0, int(done or 0) / total) if total else 0.0
    return Pace(total=total, done=int(done or 0), tonight=block.tonight_dirs or int(block.done_dirs or 0),
                worked_hours=seconds / 3600.0, night_hours=night_hours, full_seconds=float(full_seconds or 0.0),
                left_seconds=float(left_seconds or 0.0), share=share,
                whole=block.outcome == OUT_DONE and block.reason != scan_order.REASON_RESUME
                and block.why[0] not in WHY_JOINED_KINDS)


def colors(story: "Story", palette: Sequence[str], other: str) -> Dict[str, str]:
    """계정마다 한 색 - 이 실행에서 시작한 차례대로 `palette` 를 앞에서부터 (색이 계정을 따라가고,
    새로 시작한 계정이 앞 계정의 색을 바꾸지 않는다). 모자라면 `other`, 시작 못 한 계정도 `other`."""

    out: Dict[str, str] = {}
    started = sorted((block for block in story.blocks if block.started is not None),
                     key=lambda block: (block.started, block.position))
    for block in started:
        out[block.account_id] = palette[len(out)] if len(out) < len(palette) else other
    for block in story.blocks:
        out.setdefault(block.account_id, other)
    return out


def _column(row, name: str):
    return row[name] if name in row.keys() else None


# 끝난 계정의 시간대별 양 - `{"run": (자료 폴더, 실행), (계정, 시작, 끝): (폴더, 결과 줄)}` (실행이 바뀌면 비운다)
_HOURS_CACHE: Dict = {}


def _add_hours(data_dir: Path, story: Story, rows) -> Dict[str, list]:
    """계정마다 그 실행에서 시간마다 끝낸 폴더 (체크포인트의 `scanned_at`)와 결과에 넣은 파일. 끝 기록이 없는(도는 중 ·
    끊긴) 계정은 잰 폴더 수도 이것으로 채운다. 못 읽어도 이야기는 선다.

    읽은 결과 줄을 돌려준다 `{계정: [(때, 파일, KB, 다시 읽지 않은 파일)]}` (`scan_store.unit_files`)."""

    started = {row["account_id"]: (row["started_at"], _until(row, story), row["status"])
               for row in rows if row["started_at"]}
    units: Dict[str, list] = {}
    if not started:
        return units
    if _HOURS_CACHE.get("run") != (str(data_dir), story.run_id):
        _HOURS_CACHE.clear()
        _HOURS_CACHE["run"] = (str(data_dir), story.run_id)
    try:
        with scan_store.session(Path(data_dir)) as conn:
            for block in story.blocks:
                if block.account_id not in started:
                    continue
                since, until, status = started[block.account_id]
                # 끝난 계정은 바뀌지 않는다 - 도는 밤에 1분마다 다시 읽을 때 도는 계정만 센다
                key = (block.account_id, since, until)
                held = _HOURS_CACHE.get(key)
                if held is None:
                    held = (journal.hourly(conn, block.account_id, since, until),
                            scan_store.unit_files(conn, block.account_id, since, until))
                    if until and status != journal.RUNNING:
                        _HOURS_CACHE[key] = held
                hours, units[block.account_id] = held
                block.hour_files, kept = _files_by_hour(units[block.account_id])
                block.hour_kept = kept if block.backup else []
                for hour, dirs, kb in hours:
                    local = _local(f"{hour}:00:00+00:00")
                    if local is not None:
                        block.hours.append((local.replace(minute=0, second=0, microsecond=0), dirs, kb))
                if block.done_dirs is None and block.hours:
                    block.done_dirs = block.tonight_dirs
    except Exception:  # pragma: no cover - 방어적 처리 (시간대별은 덤이다)
        import logging

        logging.getLogger(__name__).debug("시간대별 양을 읽지 못했습니다", exc_info=True)
    return units


def _files_by_hour(units) -> Tuple[list, list]:
    """`(시간마다 [(정시, 파일, KB)], 시간마다 [(정시, 다시 읽지 않은 파일)])` - 하나라도 모르면 그 시간은 None."""

    hours: Dict[datetime, list] = {}
    for when, files, kb, kept in units:
        local = _local(when)
        if local is not None and files is not None:
            tally = hours.setdefault(_floor(local), [0, 0, 0])
            tally[0] += files
            tally[1] += kb
            tally[2] = None if kept is None or tally[2] is None else tally[2] + kept
    told = sorted(hours.items())
    return [(hour, files, kb) for hour, (files, kb, _kept) in told], [(hour, kept) for hour, (_files, _kb, kept) in told]


def _clock(moment: Optional[datetime]) -> str:
    return moment.strftime("%H:%M") if moment else "?"


def _took(seconds: Optional[float]) -> str:
    if seconds is None:
        return "?"
    minutes = int(seconds // 60)
    return f"{minutes // 60}h{minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


# 결과의 까닭 열쇠 (`Block.why`) - 화면 글 `night.why.<열쇠>`
WHY_WAITING = "waiting"            # 지금 도는 실행 - 아직 차례를 기다림
WHY_PROJECTS_FIRST = "projects_first"  # 옛 기록 - 못 끝낸 프로젝트가 있어 백업 차례를 열지 않음
WHY_AFTER_PROJECTS = "after_projects"  # 밤 - 프로젝트 몫이 시간창 끝까지 감
WHY_LANE_DIED = "lane_died"        # 같은 갈래의 앞 계정에서 프로세스가 죽음
WHY_STOPPED = "stopped"            # 멈춤 요청 · 잠금 잃음으로 실행이 끝남
WHY_RUN_ERROR = "run_error"        # 실행이 오류로 끝남
WHY_WINDOW = "window"              # 시간창 끝 - 같은 갈래 앞 계정들이 시간을 다 씀
WHY_DIED_HERE = "died_here"        # 이 계정을 재던 갈래 프로세스가 죽음 (끝 코드)
WHY_NO_END = "no_end"              # 끝을 적지 못함 (DB 잠김 등)
WHY_KILLED = "killed"              # 실행째 끊김 - 부모 프로세스가 죽었거나 장비가 다시 켜짐
WHY_ERROR = "error"                # 재다 오류 - E 코드와 글
WHY_ERROR_UNKNOWN = "error_unknown"
WHY_CARRY = "carry"                # 스캔 시간이 끝나 멈춤 - 다음 실행이 잇는다
WHY_CARRY_STOP = "carry_stop"      # 시간이 남았는데 실행이 멈춤 (멈춤 요청 · 잠금 잃음 · 실행째 오류)
WHY_JOINED = "joined"              # 끝냄 - 앞 실행에서 재던 것을 이어서 (바퀴 전체는 몇 번에 나눠 얼마)
WHY_JOINED_LEAST = "joined_least"  # 위와 같은데 그 바퀴의 처음은 기록 밖 (`HISTORY_DAYS` 보다 전)
WHY_JOINED_KINDS = (WHY_JOINED, WHY_JOINED_LEAST)
WHY_BACKUP_DAY = "backup_day"      # 옛 기록 - 평일 밤에는 백업을 열지 않던 규칙 (판 .18.3 ~ .26.2)
WHY_NO_ROOTS = "no_roots"          # 백업 계정인데 담기는 위치가 없어 재지 않음
WHY_RUN_KILLED = "run_killed"      # 실행째 끊겨 이 계정까지 오지 못함
WHY_GUARD = "guard"                # 시간창 끝 - 안전장치가 세기를 낮춰 갈래가 거기까지 못 옴 (2026-12-24)


def explain(story: Story) -> None:
    """계정마다 결과의 까닭 (`Block.why`) - 밤 기록의 까닭과 실행의 끝, 같은 갈래 앞 계정으로."""

    lanes: Dict[Tuple[int, int], List[Block]] = {}
    for block in story.blocks:
        lanes.setdefault((block.phase, block.lane), []).append(block)
    died = {key: next((b for b in blocks if b.note == journal.NOTE_LANE_DIED), None)
            for key, blocks in lanes.items()}
    end = _clock(story.ended)
    for block in story.blocks:
        outcome = block.outcome
        if outcome == OUT_NOT_REACHED:
            block.why = _why_not_reached(story, block, lanes.get((block.phase, block.lane), []),
                                         died.get((block.phase, block.lane)), end)
        elif outcome == OUT_CUT:
            if block.note == journal.NOTE_LANE_DIED:
                block.why = (WHY_DIED_HERE, {"detail": block.note_detail or "-"})
            elif block.note == journal.NOTE_NO_END:
                block.why = (WHY_NO_END, {"end": end})
            else:
                block.why = (WHY_KILLED, {"end": end})
        elif outcome == OUT_FAILED:
            if block.note_detail:
                code, _sep, text = block.note_detail.partition(" ")
                if not code.startswith("E-"):
                    code, text = "", block.note_detail
                block.why = (WHY_ERROR, {"code": code or "-", "text": text or "-"})
            else:
                block.why = (WHY_ERROR_UNKNOWN, {})
        elif outcome == OUT_CARRY:
            block.why = (WHY_CARRY if story.status == "paused" and story.end_code != scan_store.runs.END_LEFT
                         else WHY_CARRY_STOP,
                         {"end": _clock(block.ended or story.ended)})
        elif outcome == OUT_SKIPPED and block.note == journal.NOTE_NO_ROOTS:
            block.why = (WHY_NO_ROOTS, {})


def _why_not_reached(story: Story, block: Block, lane: List[Block], died: Optional[Block],
                     end: str) -> Tuple[str, Dict[str, str]]:
    if block.note == journal.NOTE_BACKUP_DAY:
        return WHY_BACKUP_DAY, {}
    if block.note == journal.NOTE_PROJECTS_FIRST:
        return WHY_PROJECTS_FIRST, {"names": block.note_detail or "-"}
    if block.note == journal.NOTE_LANE_DIED:      # 시작하기도 전에 갈래가 죽었다
        return WHY_DIED_HERE, {"detail": block.note_detail or "-"}
    if story.running:
        return WHY_WAITING, {}
    if story.dead:
        return WHY_RUN_KILLED, {"end": end}
    if died is not None and died.position < block.position:
        return WHY_LANE_DIED, {"name": died.name, "at": _clock(died.ended)}
    if story.status == "stopped":
        return WHY_STOPPED, {"end": end}
    if story.status == "error":
        return WHY_RUN_ERROR, {"end": end}
    if block.phase > 0 and story.mode in NIGHT_MODES and story.later_from is None:
        return WHY_AFTER_PROJECTS, {"end": end}      # 백업 차례가 열리지도 못했다
    if block.lane == journal.LANE_OPEN:
        # 판 .24.1 부터 - 빈 갈래가 집어 가니, 끝날 때까지 갈래를 쥐고 있던 계정들이 까닭이다. 뒤 몫(백업)이면 앞
        # 몫도 - 두 몫이 함께 돈다 (판 .30.1 부터)
        ahead = [other for other in story.blocks if other.started is not None and other.phase <= block.phase
                 and other.outcome in (OUT_CARRY, OUT_CUT)]
    else:
        ahead = [other for other in lane if other.position < block.position and other.started is not None]
    text = " · ".join(f"{other.name} {_took(other.seconds if other.ended else None)}" for other in ahead) or "-"
    if story.slowed:
        usage = story.usage
        return WHY_GUARD, {"end": end, "ahead": text, "top": usage.top or "?",
                           "share": str(int(round(100 * usage.full_share))),
                           "level": usage.longest_lowered() or "-"}
    return WHY_WINDOW, {"end": end, "ahead": text}


def _add_guard(story: Story, events) -> None:
    for event in events or ():
        if str(event.get("run_id") or "") != story.run_id:
            continue
        kind = event.get("kind")
        if kind == loadguard.KIND_HOLD:
            when = event.get("_at")
            if isinstance(when, datetime):
                story.holds.append(when.astimezone().replace(tzinfo=None) if when.tzinfo else when)
        elif kind in (loadguard.KIND_DOWN, loadguard.KIND_ASIDE):
            story.downs += 1
            to = str(event.get("to") or "")
            if to and (not story.lowest or loadguard.weight(to) < loadguard.weight(story.lowest)):
                story.lowest = to
        story.top = str(event.get("top") or story.top)


# 까닭 열쇠 -> 화면 글 열쇠 (`night.reason.*`)
REASONS = (scan_order.REASON_RESUME, scan_order.REASON_NEVER, scan_order.REASON_OVERDUE,
           scan_order.REASON_CHANGED, scan_order.REASON_AGE, scan_order.REASON_PICKED)
