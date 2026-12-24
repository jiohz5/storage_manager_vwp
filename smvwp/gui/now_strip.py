"""지금 도는 상세 스캔을 알약으로 - 무슨 스캔 · 몇으로 · 우리 몫 (`scan_now`).

진행 보기 · 상세 스캔 머리 · 서버 부하 창이 같이 쓴다. 글은 알약에, 긴 설명은 툴팁에.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from ..qt.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import formatting, freshness, i18n, scan_now
from ..scheduler import ThreadWorker
from . import visuals
from .overview_widgets import Chip

KIND_KEYS = {
    "cron": "scan.kind.cron",
    "daytime": "scan.kind.daytime",
    "gui": "scan.kind.gui",
    "terminal": "scan.kind.terminal",
}
# 판정 -> 알약 색 (`loadwatch.LEVEL_*`).
VERDICT_CHIPS = {"ok": "tier_normal", "watch": "tier_warn", "busy": "tier_alert"}

ChipSpec = Tuple[str, str, str]   # (글, 알약 종류, 툴팁)


def kind_text(triggered_by: str) -> str:
    """`scan_runs.triggered_by` -> '밤 스캔' · '낮 스캔' · '창에서 연 스캔' · '터미널에서 연 스캔'."""

    return i18n.t(KIND_KEYS.get(str(triggered_by or ""), "scan.kind.other"))


def elapsed_text(seconds: Optional[float]) -> str:
    if seconds is None:
        return "-"
    seconds = int(seconds)
    if seconds < 60:
        return i18n.t("now.elapsed.seconds", n=seconds)
    minutes = seconds // 60
    if minutes < 60:
        return i18n.t("now.elapsed.minutes", n=minutes)
    return i18n.t("now.elapsed.hours", h=minutes // 60, m=minutes % 60)


def _age(at, now: Optional[datetime] = None) -> str:
    """툴팁 끝 '잰 때 · 방금' - 몇 초마다 잰 값인지 2분 표본인지 보이게."""

    moment = scan_now._parse(at)
    if moment is None:
        return ""
    seconds = ((now or datetime.now(timezone.utc)) - moment).total_seconds()
    return i18n.t("now.measured_ago", ago=freshness.format_age(max(0.0, seconds)))


def _count(value: float) -> str:
    if value >= 10000:
        return f"{value / 1000:.0f}k"
    if value >= 1000:
        return f"{value / 1000:.1f}k"
    return f"{value:.0f}"


def strength_chips(now: "scan_now.Now") -> List[ChipSpec]:
    """무슨 스캔이 몇으로 - 종류, 시작·장비, 동시 볼륨(지금 허용), 계정 안 동시."""

    info = now.info or {}
    chips: List[ChipSpec] = [(kind_text(now.triggered_by), "doing", i18n.t("now.chip.kind_tip"))]
    if info.get("picked"):      # 사람이 골라 돌린 것 (2026-12-24)
        chips.append((i18n.t("now.chip.picked", count=len(info["picked"])), "doing", ", ".join(info["picked"])))
    if now.daytime:
        chips.append((i18n.t("now.chip.day_mode"), "tier_warn", i18n.t("now.chip.day_mode_tip")))
    started = info.get("started_at")
    if started:
        chips.append((i18n.t("now.chip.started", time=formatting.local_minute_text(started)[-5:],
                             host=now.host or "?"), "soft", formatting.local_minute_text(started)))
    volumes = int(info.get("volumes") or 0)
    guard = info.get("guard") or {}
    if volumes:
        allowed = info.get("allowed")
        if not guard and allowed is not None and int(allowed) < volumes:   # 안전장치 전 판의 스캔
            chips.append((i18n.t("now.chip.volumes_allowed", allowed=int(allowed), count=volumes),
                          "tier_warn", i18n.t("now.chip.volumes_allowed_tip")))
        else:
            chips.append((i18n.t("now.chip.volumes", count=volumes), "done",
                          i18n.t("now.chip.volumes_tip")))
    workers = int(info.get("workers") or 0)
    if workers:
        chips.append((i18n.t("now.chip.workers", count=workers), "done",
                      i18n.t("now.chip.workers_tip", engine=info.get("engine") or "-")))
    if info.get("processes"):
        chips.append((i18n.t("now.chip.processes"), "soft", i18n.t("now.chip.processes_tip")))
    chips.extend(guard_chips(guard))
    return chips


def guard_chips(guard: dict) -> List[ChipSpec]:
    """부하 안전장치 (`loadguard`) - 멈춰 지켜보는 중 · 남의 부하로 쉬는 중 · 약하게 이어 가는 중 · 낮춘 세기. 처음
    세기로 걷는 동안은 없다."""

    if not guard:
        return []
    state = guard.get("state")
    since = formatting.local_minute_text(guard.get("since"))[-5:] if guard.get("since") else "?"
    tip = i18n.t("now.chip.guard_tip", reason=guard.get("reason") or "-", since=since,
                 holds=guard.get("holds") or 0, top=guard.get("top") or "?",
                 lowest=guard.get("lowest") or "?")
    if state == "hold":
        return [(i18n.t("now.chip.guard_hold", level=guard.get("level") or "?"), "tier_alert", tip)]
    if state == "wait":
        return [(i18n.t("now.chip.guard_wait"), "tier_alert", tip)]
    if guard.get("aside"):      # 남이 바쁜 동안만 약하게 (2026-12-24) - 우리 탓으로 낮춘 것과 가른다
        return [(i18n.t("now.chip.guard_aside", level=guard.get("level") or "?", top=guard.get("top") or "?"),
                 "tier_warn", tip)]
    if guard.get("level") and guard.get("level") != guard.get("top"):
        return [(i18n.t("now.chip.guard_lowered", level=guard.get("level"), top=guard.get("top")),
                 "tier_warn", tip)]
    return []


def load_chips(now: "scan_now.Now", clock: Optional[datetime] = None) -> List[ChipSpec]:
    """우리가 지금 얼마나 얹었나 - 몇 초마다 잰 것(`live`), 없으면 2분 표본(`sample`)."""

    body = now.live or now.sample
    if not body:
        return [(i18n.t("now.chip.measuring"), "stale", i18n.t("now.chip.measuring_tip"))]
    age = _age(body.get("at"), clock)
    chips: List[ChipSpec] = []
    cpus = int(body.get("cpu_count") or 0)
    ours = body.get("ours")
    if ours is not None:
        share = f"{ours / cpus:.1f}" if cpus else "?"
        chips.append((i18n.t("now.chip.ours", pct=f"{ours:.0f}", cores=f"{ours / 100:.1f}"), "change_up",
                      i18n.t("now.chip.ours_tip", pct=share, cpus=cpus or "?",
                             processes=body.get("processes") or 0) + ("\n" + age if age else "")))
    # top 에서 몇 위 · 쓰이는 CPU 중 몇 % (`scan_now.rank_loads`) - 몇 초마다 잰 것에만 있다.
    rank = body.get("rank")
    if rank:
        chips.append((i18n.t("now.chip.rank", rank=rank), "change_up" if rank <= 3 else "soft",
                      top_tip(body.get("top") or [])))
    used_share = body.get("share")
    if used_share is not None:
        chips.append((i18n.t("now.chip.share", pct=f"{used_share:.0f}"), "soft",
                      i18n.t("now.chip.share_tip", used=f"{(body.get('used') or 0) / 100:.1f}")))
    busy = body.get("busy")
    if busy is not None:
        chips.append((i18n.t("now.chip.busy", pct=f"{busy:.0f}"), "soft",
                      i18n.t("now.chip.busy_tip") + ("\n" + age if age else "")))
    others = body.get("others")
    if others is not None:
        chips.append((i18n.t("now.chip.others", pct=f"{others:.0f}"), "soft", i18n.t("now.chip.others_tip")))
    nfs = body.get("nfs_ops")
    if nfs is not None:
        chips.append((i18n.t("now.chip.nfs", ops=_count(float(nfs))), "soft", i18n.t("now.chip.nfs_tip")))
    sample = now.sample or {}
    level = sample.get("verdict")
    if level:
        chips.append((i18n.t("now.chip.verdict", text=sample.get("verdict_text") or level),
                      VERDICT_CHIPS.get(level, "soft"), i18n.t("now.chip.verdict_tip")))
    return chips


def top_tip(top) -> str:
    """순위 알약의 툴팁 - top 처럼 큰 것부터, 우리 묶음에는 표시를."""

    lines = [i18n.t("now.top.heading")]
    for place, entry in enumerate(top, start=1):
        line = i18n.t("now.top.line", place=place, name=entry.get("name") or "?",
                      user=entry.get("user") or "?", pct=f"{float(entry.get('cpu') or 0):.0f}")
        if entry.get("ours"):
            line += "  " + i18n.t("now.top.ours", count=entry.get("count") or 1,
                                  biggest=f"{float(entry.get('biggest') or 0):.0f}")
        lines.append(line)
    return "\n".join(lines)


def share_parts(now: Optional["scan_now.Now"]) -> List[Tuple[int, str, str]]:
    """서버 CPU 전체(1000 = 100%) 가운데 우리 · 다른 작업 - 나머지는 놀고 있다."""

    body = (now.live or now.sample) if now is not None else None
    if not body:
        return []
    cpus = int(body.get("cpu_count") or 0)
    ours, others = body.get("ours"), body.get("others")
    if not cpus or ours is None or others is None:
        return []
    mine = ours / cpus
    idle = max(0.0, 100.0 - mine - others)
    return [
        (int(round(mine * 10)), "accent", i18n.t("now.bar.ours", pct=f"{mine:.0f}")),
        (int(round(others * 10)), "neutral", i18n.t("now.bar.others", pct=f"{others:.0f}",
                                                     idle=f"{idle:.0f}")),
    ]


# 세기 알약 셋 - (묶음, 글 키, 동시 볼륨 설정, 계정 안 동시 설정). 스캔 세기 창의 줄과 같다.
SPEED_ROWS = (
    ("night", "load.speed.night", "nightly_parallel_accounts", "checkpoint_workers"),
    ("weekend", "load.speed.weekend", "weekend_parallel_accounts", "checkpoint_workers"),
    ("day", "load.speed.day", "daytime_parallel_volumes", "daytime_walk_workers"),
)


def speed_chips(settings, mode: str, running: bool = False) -> List[ChipSpec]:
    """평일 밤 · 주말 밤 · 낮 세기 - 지금 실행하면 쓰는 것(도는 중이면 지금 쓰는 것)을 칠한다."""

    chips: List[ChipSpec] = []
    for name, key, volumes, workers in SPEED_ROWS:
        text = i18n.t(key, volumes=int(getattr(settings, volumes, 1)), workers=int(getattr(settings, workers, 1)))
        if name == mode:
            note = i18n.t("now.speed.running_tip" if running else "now.speed.planned_tip")
            chips.append((i18n.t("now.speed.planned", text=text), "doing",
                          note + "\n\n" + i18n.t("load.speed_tip")))
        else:
            chips.append((text, "soft", i18n.t("load.speed_tip")))
    return chips


def running_mode(now: Optional["scan_now.Now"]) -> str:
    """도는 스캔의 세기 묶음 - 판에 적힌 것 (예전 판이면 낮/주말 표시로)."""

    if now is None:
        return ""
    info = now.info or {}
    mode = str(info.get("mode") or "")
    if mode:
        return mode
    if info.get("daytime"):
        return "day"
    return "weekend" if info.get("weekend") else "night"


class NowStrip(QWidget):
    """알약 두 줄 - 위는 무슨 스캔·몇으로, 아래는 우리 몫. `show_now(None)` 이면 '없음' 하나.

    `share_bar` 면 그 아래 막대 하나 - 서버 CPU 가운데 우리 · 다른 작업 · 여유 (진행 보기 ·
    서버 부하 창). 상세 스캔 머리는 세로 예산이 빠듯해 알약만."""

    def __init__(self, parent=None, strength: bool = True, share_bar: bool = False):
        super().__init__(parent)
        self.setObjectName("nowStrip")
        self.setStyleSheet("QWidget#nowStrip { background: transparent; }")
        self._strength = strength
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(5)
        self.top = QHBoxLayout()
        self.top.setSpacing(6)
        self.bottom = QHBoxLayout()
        self.bottom.setSpacing(6)
        box.addLayout(self.top)
        box.addLayout(self.bottom)
        self.share_bar: Optional[visuals.ShareStack] = None
        if share_bar:
            self.share_bar = visuals.ShareStack()
            self.share_bar.setToolTip(i18n.t("now.bar.tip"))
            box.addWidget(self.share_bar)
            self.share_bar.setVisible(False)
        self.chips: List[Chip] = []
        self.now: Optional[scan_now.Now] = None

    def chip_texts(self) -> List[str]:
        return [chip.text() for chip in self.chips]

    def show_now(self, now: Optional["scan_now.Now"]) -> None:
        self.now = now
        visuals.clear_layout(self.top)
        visuals.clear_layout(self.bottom)
        self.chips = []
        if now is None:
            self._add(self.top, [(i18n.t("now.none"), "stale", i18n.t("now.none_tip"))])
        else:
            if self._strength:
                self._add(self.top, strength_chips(now))
            self._add(self.bottom if self._strength else self.top, load_chips(now))
        if self.share_bar is not None:
            self.share_bar.set_parts(share_parts(now), 1000)
        # 알약이 늘거나 줄었다 - 감싼 카드에 알린다. 안 알리면 보이기 전에 채운 줄(창을 열며 읽은
        # 것)의 높이를 카드가 0 으로 기억해 알약이 눌려 겹쳤다.
        self.updateGeometry()

    def _add(self, row, specs) -> None:
        for text, kind, tip in specs:
            chip = Chip(text, kind)
            chip.setToolTip(tip)
            row.addWidget(chip)
            self.chips.append(chip)
        row.addStretch(1)


class NowReader(ThreadWorker):
    """`view/now/` 의 작은 파일 몇 개를 작업 스레드에서 읽는다 (NFS 위다)."""

    THREAD_NAME = "smvwp-now"

    def __init__(self, data_dir: Path, parent=None):
        super().__init__(parent)
        self._data_dir = Path(data_dir)

    def _work(self):
        return scan_now.read(self._data_dir)
