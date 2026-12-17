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
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import scan_order, scan_store, scan_window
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

    @property
    def backup(self) -> bool:
        return self.share == journal.SHARE_BACKUP

    @property
    def seconds(self) -> Optional[float]:
        if self.started is None or self.ended is None:
            return None
        return max(0.0, (self.ended - self.started).total_seconds())

    @property
    def unread(self) -> int:
        """그 실행에서 못 잰 폴더 + 일부만 읽은 폴더."""

        return int(self.failed_dirs or 0) + int(self.partial_dirs or 0)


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

    def counts(self) -> Dict[str, int]:
        return dict(Counter(block.outcome for block in self.blocks))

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
        """뒤 몫(밤이면 백업)이 처음 시작한 때 - 첫 몫이 그때 끝났다."""

        times = [block.started for block in self.blocks if block.phase == 1 and block.started is not None]
        return min(times) if times else None


def _local(stamp) -> Optional[datetime]:
    return scan_window.local_time_of(stamp) if stamp else None


def _mode_of(run) -> str:
    mode = run["mode"] if "mode" in run.keys() else None
    if mode:
        return str(mode)
    if str(run["triggered_by"] or "") == "daytime":
        return MODE_DAY
    return MODE_WEEKEND if run["weekend_night"] else MODE_NIGHT


def _outcome(status: str, run_running: bool) -> str:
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
        return OUT_RUNNING if run_running else OUT_CUT
    return OUT_NOT_REACHED


def pick_run(conn, look_back: int = LOOK_BACK_RUNS):
    """'지난밤' 으로 보일 실행 - 가장 최근의 밤 · 주말 실행. 없으면 가장 최근 실행 (없으면 None)."""

    runs = scan_store.last_runs(conn, look_back)
    for run in runs:
        if _mode_of(run) in NIGHT_MODES:
            return run
    return runs[0] if runs else None


def load(data_dir: Path, guard_events: Optional[list] = None) -> Optional[Story]:
    """마지막 밤 실행의 이야기. 실행이 하나도 없으면 None. `guard_events` 를 안 주면 기록에서 읽는다."""

    with scan_store.session(Path(data_dir)) as conn:
        run = pick_run(conn)
        if run is None:
            return None
        rows = journal.rows(conn, run["run_id"])
    running = not run["ended_at"]
    story = Story(now=datetime.now(),
        run_id=str(run["run_id"]), mode=_mode_of(run), status=str(run["status"] or ""),
        started=_local(run["started_at"]), ended=_local(run["ended_at"]),
        parallel=int(run["parallel_accounts"] or 1) if "parallel_accounts" in run.keys() else 1,
    )
    for row in rows:
        story.blocks.append(Block(
            account_id=row["account_id"], name=row["account_name"], share=row["share"],
            reason=row["reason"], deferred=bool(row["deferred"]), phase=int(row["phase"] or 0),
            lane=int(row["lane"] or 0), volume=row["volume"] or "", status=row["status"],
            started=_local(row["started_at"]), ended=_local(row["ended_at"]),
            done_dirs=row["done_dirs"], failed_dirs=row["failed_dirs"], partial_dirs=row["partial_dirs"],
            left_dirs=row["left_dirs"], outcome=_outcome(row["status"], running),
        ))
    if guard_events is None:
        from . import loadguard

        try:
            guard_events = loadguard.read_events(Path(data_dir), days=4.0)
        except Exception:  # 안전장치 기록을 못 읽어도 이야기는 선다
            guard_events = []
    _add_guard(story, guard_events)
    return story


def _add_guard(story: Story, events) -> None:
    from . import loadguard

    for event in events or ():
        if str(event.get("run_id") or "") != story.run_id:
            continue
        kind = event.get("kind")
        if kind == loadguard.KIND_HOLD:
            when = event.get("_at")
            if isinstance(when, datetime):
                story.holds.append(when.astimezone().replace(tzinfo=None) if when.tzinfo else when)
        elif kind == loadguard.KIND_DOWN:
            story.downs += 1
            to = str(event.get("to") or "")
            if to and (not story.lowest or loadguard.weight(to) < loadguard.weight(story.lowest)):
                story.lowest = to
        story.top = str(event.get("top") or story.top)


# 까닭 열쇠 -> 화면 글 열쇠 (`night.reason.*`)
REASONS = (scan_order.REASON_RESUME, scan_order.REASON_NEVER, scan_order.REASON_OVERDUE,
           scan_order.REASON_CHANGED, scan_order.REASON_AGE)
