"""부하 시험 창 - 서버 부하 창의 '부하 시험' 단추가 연다 (`smvwp.loadtest`).

2026-12-09 "우리가 제공하는 부하 세기를 실기에서 걸어 보고, 얼마나 부하가 가는지, 낮과 밤을
어느 세기로 해야 하는지, 실제 점유율에 어떤 문제가 생기는지 보는 모드 - 피드백 코드로도".

위: 이 장비 알약(코어 · 볼륨 · 엔진 · 단계와 걸리는 시간), 단계마다 몇 초, 시작.
그 아래 '지금' 카드 (도는 동안 - `LiveCard`, 2026-12-10 "시작한 창에서 멈추고 현황을 바로바로"):
지금 단계 · 동시 요청 · 몇 초째 · 단계 n/N · 남은 시간 · 멈춤, 서버 CPU % · load(평소의 몇 배) ·
낮 · 밤 판정, 이 단계에서 읽은 파일 · 폴더 · 용량 · 초당과 시험 전체 합, 진행 막대. 1초마다 움직인다.
가운데: 단계마다 한 줄 - 세기 알약, 서버 CPU 막대(우리 · 남 · 여유), 처리량 · 우리 CPU · top 순위 ·
몫 · NFS 왕복 · 남 대기 알약, 낮 · 밤 판정, 문제 알약. 도는 단계는 3초마다 채워진다.
아래: 낮 · 평일 밤 · 주말 베스트 수치(세기 창 칸과 값, 지금 설정의 몇 배, 서버의 몇 %)와 '세기 창에
채워 열기', 피드백 코드 세 줄(SM T…)과 복사. 볼륨 늘리기 단계는 시험이 정하는 대로 줄이 늘어난다.
글은 알약에, 설명은 툴팁에 (글자 벽을 만들지 않는다).

2026-12-13 "낮에 더 세게 - 오래 걸려도 좋으니 다양하게, 훨씬 세게": 시작 옆 '빠른 · 깊은' 고르기.
깊은 시험은 단계가 스물 남짓이라 단계 줄 카드는 스크롤 안에 두고(1080 화면), 도는 줄로 저절로 내려간다.
두 번 잰 줄에는 '2번' 알약(툴팁에 바퀴마다 빠르기), 한계 찾기 줄은 '한계 찾기' 이름으로.
"""

from __future__ import annotations

import math
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from ..qt.QtCore import QEvent, Qt, QTimer, pyqtSignal
from ..qt.QtGui import QFontDatabase
from ..qt.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import config as config_module
from .. import feedback, formatting, i18n, loadtest, scan_lock, server_spec
from ..scheduler import ThreadWorker, emit_safely
from . import dialogs, icons, theme, visuals
from .overview_widgets import Chip

LEVEL_CHIPS = {"ok": "tier_normal", "watch": "tier_warn", "busy": "tier_alert"}
# 세기 알약 줄의 폭 - 단계 이름이 길어도 줄이 어긋나지 않게.
LABEL_WIDTH = 190
BAR_WIDTH = 130
# 코드 칸은 이 장비에 **있는** 고정폭 글꼴 하나로 - 화면 글꼴(Pretendard)은 숫자 사이 x 를 × 로
# 바꿔 그린다 (옮겨 칠 글자가 달라 보이면 안 된다). 없는 이름을 주면 Qt 가 화면 글꼴로 떨어진다.
# 요약 · 이 장비 사양 · 단계마다 (옛 결과 파일에는 사양 줄이 없다 - 그때는 둘)
CODE_LINES = 3
CODE_FONTS = ("DejaVu Sans Mono", "Liberation Mono", "D2Coding", "NanumGothicCoding", "Consolas",
              "Courier New")
# 단계 줄 카드의 높이 상한 - 넘으면 스크롤 (깊은 시험은 스무 줄 남짓, 1080 화면에 '지금' 카드 · 베스트 ·
# 코드와 함께 들어가게)
ROWS_MAX_HEIGHT = 330
MODES = ("quick", "deep")


def _families() -> List[str]:
    try:
        return list(QFontDatabase.families())     # Qt 6 (PySide6) - 정적
    except TypeError:
        return list(QFontDatabase().families())   # Qt 5 (PyQt5) - 인스턴스에서


def code_family(families: Optional[List[str]] = None) -> str:
    available = set(_families() if families is None else families)
    return next((name for name in CODE_FONTS if name in available), "monospace")


def _pct(value) -> str:
    return "-" if value is None else f"{value:.0f}"


def _ms(value) -> str:
    return "-" if value is None else f"{value:.1f}"


def _count(value) -> str:
    if value is None:
        return "-"
    if value >= 10000:
        return f"{value / 1000:.0f}k"
    if value >= 1000:
        return f"{value / 1000:.1f}k"
    return f"{value:.0f}"


def step_label(step) -> str:
    """'낮 설정 · 계정 안 1×2' / '바탕 (안 걸음)'."""

    if not step.lanes:
        return i18n.t("loadtest.step.base_label")
    names = " · ".join(i18n.t(f"loadtest.step.{name}") for name in step.names)
    return i18n.t("loadtest.step.label", names=names, lanes=step.lanes, workers=step.workers)


def step_tip(step) -> str:
    if not step.lanes:
        return i18n.t("loadtest.step.base_tip")
    tip = i18n.t("loadtest.step.tip", lanes=step.lanes, workers=step.workers,
                 requests=step.lanes * step.workers)
    if "limit" in step.names:
        tip += "\n" + i18n.t("loadtest.step.limit_tip")
    return tip


def bar_parts(ours, others, cpus) -> list:
    """서버 CPU 전체(1000 = 100%) 가운데 우리 · 남 - 나머지는 여유 (`now_strip.share_parts` 와 같은 꼴)."""

    if not cpus or ours is None or others is None:
        return []
    mine = ours / cpus
    idle = max(0.0, 100.0 - mine - others)
    tip = i18n.t("loadtest.bar.tip", ours=f"{mine:.0f}", others=f"{others:.0f}", idle=f"{idle:.0f}")
    return [(int(round(mine * 10)), "ours", tip), (int(round(others * 10)), "others", tip)]


def value_chips(values: dict, baseline_rtt=None) -> List[tuple]:
    """(글, 알약 종류, 툴팁) - 몇 초마다 잰 한 벌(`loadtest.Meter`)이든 단계 평균이든 같은 꼴로."""

    chips = []
    if values.get("rate") is not None:
        tip = i18n.t("loadtest.chip.rate_tip")
        if values.get("files"):
            tip += "\n" + i18n.t("loadtest.chip.read", files=f"{int(values['files']):,}",
                                   size=formatting.format_kb(int(values.get("kb") or 0)),
                                   seconds=f"{float(values.get('seconds') or 0):.0f}")
        chips.append((i18n.t("loadtest.chip.rate", rate=_count(values["rate"])), "done", tip))
    ours = values.get("ours")
    if ours is not None:
        tip = i18n.t("loadtest.chip.ours_tip", peak=_pct(values.get("ours_peak", ours)))
        machine = server_spec.machine_share(ours, values.get("cpu_count"))
        if machine is not None:
            tip += "\n" + i18n.t("loadtest.chip.ours_machine", cores=f"{ours / 100:.1f}",
                                  cpus=values.get("cpu_count"), pct=f"{machine:.1f}")
        chips.append((i18n.t("loadtest.chip.ours", pct=_pct(ours)),
                      "tier_warn" if loadtest.heavy_for_day(ours, values.get("cpu_count")) else "change_up", tip))
    # top 순위와 쓰이는 CPU 중 몫은 한 알약 - 줄이 1080 폭을 넘지 않게. 남 CPU 는 막대에.
    rank, share = values.get("rank"), values.get("share")
    if rank:
        text = i18n.t("loadtest.chip.rank", rank=rank)
        if share is not None:
            text += " · " + i18n.t("loadtest.chip.share", pct=_pct(share))
        chips.append((text, "change_up" if rank <= 3 else "soft",
                      i18n.t("loadtest.chip.rank_tip") + "\n" + i18n.t("loadtest.chip.share_tip")))
    if values.get("rtt") is not None:
        tip = i18n.t("loadtest.chip.rtt_tip", peak=_ms(values.get("rtt_peak", values["rtt"])),
                     base=_ms(baseline_rtt))
        if values.get("ref_rtt") is not None:
            key = ("loadtest.chip.rtt_ref_quiet" if values.get("ref") == "quiet"
                   else "loadtest.chip.rtt_ref_base")
            tip += "\n" + i18n.t(key, ms=_ms(values["ref_rtt"]))
        if values.get("queue") is not None:
            tip += "\n" + i18n.t("loadtest.chip.queue_tip", ms=f"{values['queue']:.2f}")
        chips.append((i18n.t("loadtest.chip.rtt", ms=_ms(values["rtt"])), "soft", tip))
    blocked = values.get("blocked")
    if blocked is not None:
        chips.append((i18n.t("loadtest.chip.blocked", count=f"{blocked:.0f}" if blocked == int(blocked)
                             else f"{blocked:.1f}"), "soft",
                      i18n.t("loadtest.chip.blocked_tip", peak=values.get("blocked_peak", blocked))))
    rates = values.get("rates") or []
    if (values.get("rounds") or 1) > 1:
        chips.append((i18n.t("loadtest.chip.rounds", n=values["rounds"]), "soft",
                      i18n.t("loadtest.chip.rounds_tip", rates=" / ".join(_count(rate) for rate in rates),
                             rtts=" / ".join(_ms(rtt) for rtt in values.get("rtts") or []))))
    return chips


def sample_values(sample: dict) -> dict:
    return {"ours": sample.get("ours"), "rank": sample.get("rank"), "share": sample.get("share"),
            "others": sample.get("others"), "rtt": sample.get("rtt"),
            "blocked": sample.get("blocked_others"), "cpu_count": sample.get("cpu_count")}


def result_values(step) -> dict:
    return {"rate": step.rate if step.lanes else None, "ours": step.ours, "ours_peak": step.ours_peak,
            "rank": step.rank if step.lanes else None, "share": step.share if step.lanes else None,
            "others": step.others, "rtt": step.rtt, "rtt_peak": step.rtt_peak,
            "blocked": step.blocked, "blocked_peak": step.blocked_peak, "cpu_count": step.cpu_count,
            "files": getattr(step, "files", 0) if step.lanes else None,
            "kb": getattr(step, "kb", 0) if step.lanes else None, "seconds": step.seconds,
            "queue": step.queue, "ref": step.ref, "ref_rtt": step.ref_rtt if step.lanes else None,
            "rounds": step.rounds, "rates": step.rates, "rtts": step.rtts}


def spec_chips(spec) -> List[tuple]:
    """(글, 툴팁) - CPU · 메모리 · NFS 와 링크. 모르는 것은 빼고."""

    model = server_spec.model_code(spec.model).replace("_", " ")
    if spec.cores:
        cpu = i18n.t("loadtest.chip.cpu", threads=spec.threads or "?", cores=spec.cores)
    else:
        cpu = i18n.t("loadtest.chip.cpu_threads", threads=spec.threads or "?")
    kind = (i18n.t("loadtest.spec.virtual") if spec.virtual else i18n.t("loadtest.spec.metal")
            if spec.virtual is not None else "")
    cpu_tip = i18n.t("loadtest.chip.cpu_tip", model=model or "?", sockets=spec.sockets or "?",
                     ghz=f"{spec.ghz:.1f}" if spec.ghz else "?", kind=kind or "?",
                     os=spec.os_name or "?", kernel=spec.kernel or "?", vendor=spec.vendor or "?")
    chips = [(cpu, cpu_tip)]
    if spec.memory_gb is not None:
        chips.append((i18n.t("loadtest.chip.memory", gb=f"{spec.memory_gb:.0f}"),
                      i18n.t("loadtest.chip.memory_tip",
                             swap=f"{spec.swap_gb:.0f}" if spec.swap_gb is not None else "?")))
    if spec.nfs_mounts or spec.link_mbps:
        parts = []
        if spec.nfs_mounts:
            parts.append("NFS v" + ("/".join(spec.nfs_versions) or "?"))
        if spec.link_mbps:
            parts.append(f"{spec.link_mbps / 1000:g}Gb")
        chips.append((" · ".join(parts), i18n.t(
            "loadtest.chip.nfs_tip", mounts=spec.nfs_mounts, versions="/".join(spec.nfs_versions) or "?",
            protos="/".join(spec.nfs_protos) or "?",
            rsize=spec.rsize_kb if spec.rsize_kb is not None else "?",
            nconnect=spec.nconnect if spec.nconnect is not None else "?",
            links=spec.links, link=f"{spec.link_mbps / 1000:g}" if spec.link_mbps else "?")))
    return chips


# 남이 느끼는 것 · 위험 - 빨강, 나머지(캐시 · 끊김 · 두 번 다름 · 한계 찾기 …)는 회색
ALERT_PROBLEMS = "rqducmh"


def problem_chips(problems: str) -> List[tuple]:
    return [(i18n.t(f"loadtest.problem.{letter}"), "tier_alert" if letter in ALERT_PROBLEMS else "stale",
             loadtest.PROBLEM_NAMES.get(letter, letter)) for letter in problems]


def end_text(result) -> str:
    count = len(result.steps)
    if result.end == loadtest.END_ERROR:
        return i18n.t("loadtest.end.error", message=result.error or "?")
    return i18n.t(f"loadtest.end.{result.end}", count=count)


class _ChipRow(QWidget):
    """알약 몇 개를 한 줄로 - 통째로 갈아 끼운다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("loadtestChips")
        self.setStyleSheet("QWidget#loadtestChips { background: transparent; }")
        self._box = QHBoxLayout(self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(4)
        self.chips: List[Chip] = []

    def set_chips(self, specs: List[tuple]) -> None:
        for chip in self.chips:
            self._box.removeWidget(chip)
            # 지워질 때까지(다음 이벤트 고리) 옛 자리에 남아 새 알약 밑에 비치지 않게
            chip.hide()
            chip.deleteLater()
        self.chips = []
        for text, kind, tip in specs:
            chip = Chip(text, kind)
            chip.setToolTip(tip)
            self._box.addWidget(chip)
            self.chips.append(chip)
        self.updateGeometry()

    def texts(self) -> List[str]:
        return [chip.text() for chip in self.chips]


BEST_NAME_WIDTH = 110


def pass_chip(step, work, night_hours: float = 8.0) -> Optional[tuple]:
    """이 세기로 등록 계정 한 바퀴 `(글, 알약, 툴팁)` - 모르면 None (`loadtest.pass_seconds`)."""

    seconds = loadtest.pass_seconds(step, work)
    if seconds is None:
        return None
    nights = max(1, math.ceil(seconds / 3600 / night_hours)) if night_hours > 0 else 1
    tip = [i18n.t("loadtest.chip.pass_tip", files=f"{work.files:,}", accounts=work.accounts,
                  volumes=len(work.volumes), biggest=f"{work.volumes[0][1]:,}", hours=f"{night_hours:.0f}")]
    if work.unknown:
        tip.append(i18n.t("loadtest.chip.pass_unknown", count=len(work.unknown), names=", ".join(work.unknown[:5])))
    if work.backups:
        tip.append(i18n.t("loadtest.chip.pass_backups", count=work.backups))
    return (i18n.t("loadtest.chip.pass", when=duration_text(seconds), nights=nights),
            "tier_warn" if nights > 1 else "change_up", "\n".join(tip))


def best_chips(best, cpus=None, passing: Optional[tuple] = None) -> List[tuple]:
    """(글, 알약 종류, 툴팁) - 설정 칸과 값, 빠르기, 한 바퀴 예상, 지금 설정과 견줌, 우리 몫, NFS."""

    step = best.step
    now = best.current_key.replace("x", "×") if best.current_key else "?"
    chips = [(i18n.t("loadtest.best.setting", name=i18n.t(f"speed.field.{key}"), value=value), "done",
              i18n.t(f"speed.field.{key}.tip")) for key, value in best.values().items()]
    if step.rate is not None:
        chips.append((i18n.t("loadtest.chip.rate", rate=_count(step.rate)), "soft", i18n.t("loadtest.chip.rate_tip")))
    if passing is not None:
        chips.append(passing)
    if best.same:
        chips.append((i18n.t("loadtest.best.same"), "soft", ""))
    elif best.gain is not None:
        busy = best.current is not None and best.current.night == "busy"
        text = i18n.t("loadtest.best.gain", now=now, gain=f"{best.gain:.1f}")
        if busy:
            text += " · " + i18n.t("loadtest.best.now_busy")
        chips.append((text, "tier_warn" if busy else ("change_up" if best.gain >= loadtest.SCALING_GAIN else "soft"),
                      i18n.t("loadtest.best.gain_tip", now=now, now_rate=_count(best.current.rate),
                             rate=_count(step.rate))))
    elif best.current_skipped:
        chips.append((i18n.t("loadtest.best.now_skipped", now=now), "stale", ""))
    if step.ours is not None:
        if cpus:
            text = i18n.t("loadtest.best.ours", cores=f"{step.ours / 100:.1f}", pct=f"{step.ours / cpus:.1f}")
        else:
            text = i18n.t("loadtest.chip.ours", pct=_pct(step.ours))
        chips.append((text, "tier_warn" if loadtest.heavy_for_day(step.ours, cpus) else "change_up",
                      i18n.t("loadtest.best.ours_tip", ours=_pct(step.ours), cpus=cpus or "?")))
    if step.rtt is not None:
        chips.append((i18n.t("loadtest.chip.rtt", ms=_ms(step.rtt)), "soft", ""))
    return chips


class BestRow(QWidget):
    """한 기간 - 이름 알약, 고른 세기, 설정 칸 · 값과 잰 것."""

    def __init__(self, period: str, parent=None):
        super().__init__(parent)
        self.period = period
        self.setObjectName("loadtestBest")
        self.setStyleSheet("QWidget#loadtestBest { background: transparent; }")
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self.name_chip = Chip(i18n.t(f"loadtest.best.{period}"), "soft")
        self.name_chip.setToolTip(i18n.t(f"loadtest.best.{period}_tip"))
        self.name_chip.setFixedWidth(BEST_NAME_WIDTH)
        box.addWidget(self.name_chip)
        self.key_chip = Chip("", "unseen")
        box.addWidget(self.key_chip)
        self.values = _ChipRow()
        box.addWidget(self.values)
        box.addStretch(1)

    def set_best(self, best, cpus=None, passing: Optional[tuple] = None) -> None:
        if best is None:
            self.key_chip.setText(i18n.t("loadtest.best.waiting"))
            self.key_chip.set_kind("unseen")
            self.key_chip.setToolTip("")
            self.values.set_chips([])
        elif best.step is None:
            self.key_chip.setText(i18n.t("loadtest.best.none"))
            self.key_chip.set_kind("unseen")
            self.key_chip.setToolTip(i18n.t("loadtest.best.none_tip"))
            self.values.set_chips([])
        else:
            self.key_chip.setText(f"{best.step.lanes}×{best.step.workers}")
            self.key_chip.set_kind("tier_normal")
            self.key_chip.setToolTip(step_tip(best.step))
            self.values.set_chips(best_chips(best, cpus, passing))
        self.updateGeometry()

    def texts(self) -> List[str]:
        return [self.key_chip.text()] + self.values.texts()


class StepRow(QWidget):
    """단계 하나 - 세기 알약, 서버 CPU 막대, 값 알약, 판정, 문제, 상태."""

    def __init__(self, step, parent=None):
        super().__init__(parent)
        self.step = step
        self.setObjectName("loadtestRow")
        self.setStyleSheet("QWidget#loadtestRow { background: transparent; }")
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self.label_chip = Chip(step_label(step), self._label_kind())
        self.label_chip.setToolTip(step_tip(step))
        self.label_chip.setFixedWidth(LABEL_WIDTH)
        box.addWidget(self.label_chip)
        self.bar = visuals.ShareStack()
        self.bar.setFixedWidth(BAR_WIDTH)
        box.addWidget(self.bar)
        self.values = _ChipRow()
        box.addWidget(self.values)
        self.level_chip = Chip("", "soft")
        self.level_chip.setToolTip(i18n.t("loadtest.chip.level_tip"))
        self.level_chip.setVisible(False)
        box.addWidget(self.level_chip)
        self.problems = _ChipRow()
        box.addWidget(self.problems)
        box.addStretch(1)
        self.state_chip = Chip(i18n.t("loadtest.state.waiting"), "unseen")
        box.addWidget(self.state_chip)
        self.state = "waiting"

    def _label_kind(self, running: bool = False) -> str:
        if running:
            return "doing"
        return "done" if self.step.lanes else "soft"

    def _set_state(self, state: str, text: str, kind: str, tip: str = "") -> None:
        self.state = state
        self.label_chip.set_kind(self._label_kind(state == "running"))
        self.state_chip.setText(text)
        self.state_chip.set_kind(kind)
        self.state_chip.setToolTip(tip)
        self.state_chip.setVisible(bool(text))

    def reset(self) -> None:
        self.bar.set_parts([], 0)
        self.values.set_chips([])
        self.problems.set_chips([])
        self.level_chip.setVisible(False)
        self._set_state("waiting", i18n.t("loadtest.state.waiting"), "unseen")

    def set_phase(self, phase: str, seconds: float = 0) -> None:
        if phase == "rest":
            self._set_state("rest", i18n.t("loadtest.state.rest"), "stale")
        elif phase == "prepare":
            self._set_state("prepare", i18n.t("loadtest.state.prepare"), "stale")
        else:
            self._set_state("running", i18n.t("loadtest.state.running", elapsed=0, seconds=int(seconds)),
                            "doing")

    def set_live(self, sample: dict, elapsed: float, seconds: float, baseline_rtt=None) -> None:
        self._set_state("running", i18n.t("loadtest.state.running", elapsed=int(elapsed),
                                          seconds=int(seconds)), "doing")
        self.bar.set_parts(bar_parts(sample.get("ours"), sample.get("others"), sample.get("cpu_count")), 1000)
        self.bar.setToolTip(self.bar.parts()[0][2] if self.bar.parts() else "")
        self.values.set_chips(value_chips(sample_values(sample), baseline_rtt))

    def set_result(self, step, baseline_rtt=None, passing: Optional[tuple] = None) -> None:
        self._set_state("done", "", "soft")
        self.bar.set_parts(bar_parts(step.ours, step.others, step.cpu_count), 1000)
        self.bar.setToolTip(self.bar.parts()[0][2] if self.bar.parts() else "")
        self.values.set_chips(value_chips(result_values(step), baseline_rtt) + ([passing] if passing else []))
        self.level_chip.setText(i18n.t("loadtest.chip.level", day=i18n.t(f"loadtest.level.{step.day}"),
                                       night=i18n.t(f"loadtest.level.{step.night}")))
        self.level_chip.set_kind(LEVEL_CHIPS.get(step.night, "soft"))
        reasons = "\n".join(step.reasons)
        self.level_chip.setToolTip(i18n.t("loadtest.chip.level_tip") + ("\n" + reasons if reasons else ""))
        self.level_chip.setVisible(True)
        self.problems.set_chips(problem_chips(step.problems))

    def set_skipped(self) -> None:
        self._set_state("skipped", i18n.t("loadtest.state.skipped"), "unseen",
                        i18n.t("loadtest.state.skipped_tip"))


LEVEL_ORDER = ("ok", "watch", "busy")
# load average 를 논리 CPU 하나당으로 - 이보다 낮으면 여유, 1 을 넘으면 CPU 보다 일이 많다.
LOAD_WATCH_PER_CPU = 0.7
LOAD_BUSY_PER_CPU = 1.0
LIVE_TICK_MS = 1000


def duration_text(seconds: float) -> str:
    """'45초' · '6분 12초' · '1시간 3분' - 걸린 시간."""

    seconds = max(0, int(seconds))
    if seconds < 60:
        return i18n.t("loadtest.live.secs", s=seconds)
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:
        return i18n.t("loadtest.live.mins", m=minutes, s=rest)
    return i18n.t("loadtest.live.hours", h=minutes // 60, m=minutes % 60)


def left_text(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    if seconds >= 60:
        return i18n.t("loadtest.live.left", minutes=max(1, round(seconds / 60)))
    return i18n.t("loadtest.live.left_seconds", seconds=seconds)


def threads_text(step) -> str:
    if not step.lanes:
        return i18n.t("loadtest.live.threads_base")
    return i18n.t("loadtest.live.threads", requests=step.lanes * step.workers, lanes=step.lanes,
                  workers=step.workers)


def load_chip(sample: dict, usual: Optional[float]) -> Optional[tuple]:
    """load average - 지금(1분)과 평소(시험 걸기 전 15분 평균)의 몇 배, 논리 CPU 하나당으로 색."""

    now = sample.get("load1")
    if now is None:
        return None
    cpus = sample.get("cpu_count") or 0
    per = now / cpus if cpus else None
    kind = ("tier_normal" if per is None or per < LOAD_WATCH_PER_CPU
            else "tier_warn" if per < LOAD_BUSY_PER_CPU else "tier_alert")
    if usual is not None and usual >= 0.05:
        text = i18n.t("loadtest.live.load", now=f"{now:.1f}", ratio=f"{now / usual:.1f}")
    else:
        text = i18n.t("loadtest.live.load_plain", now=f"{now:.1f}")

    def num(value):
        return "?" if value is None else f"{value:.2f}"

    tip = i18n.t("loadtest.live.load_tip", one=num(now), five=num(sample.get("load5")),
                 fifteen=num(sample.get("load15")), per=num(per), cpus=cpus or "?", usual=num(usual))
    return text, kind, tip


def live_level(settings, sample: dict) -> Optional[tuple]:
    """(글, 알약 종류, 툴팁) - 지금 잰 한 벌의 낮 · 밤 판정 (`loadtest.judge_sample`)."""

    if not sample:
        return None
    day, night, reasons = loadtest.judge_sample(settings, sample)
    worst = max(day, night, key=lambda level: LEVEL_ORDER.index(level) if level in LEVEL_ORDER else 0)
    tip = i18n.t("loadtest.chip.level_tip") + ("\n" + "\n".join(reasons) if reasons else "")
    return (i18n.t("loadtest.chip.level", day=i18n.t(f"loadtest.level.{day}"),
                   night=i18n.t(f"loadtest.level.{night}")), LEVEL_CHIPS.get(worst, "soft"), tip)


def seen_chips(seen, elapsed: float) -> List[tuple]:
    """이 단계에서 갈래가 지금까지 읽은 것 - 파일 · 폴더 · 용량 · 초당."""

    files, dirs, kb = seen
    tip = i18n.t("loadtest.live.seen_tip")
    chips = [(i18n.t("loadtest.live.files", n=f"{int(files):,}"), "done", tip),
             (i18n.t("loadtest.live.dirs", n=f"{int(dirs):,}"), "soft", tip),
             (formatting.format_kb(int(kb)), "change_up", i18n.t("loadtest.live.size_tip"))]
    if elapsed > 0:
        chips.append((i18n.t("loadtest.chip.rate", rate=_count((files + dirs) / elapsed)), "soft",
                      i18n.t("loadtest.chip.rate_tip")))
    return chips


def nfs_chips(sample: dict, baseline_rtt=None) -> List[tuple]:
    chips = []
    if sample.get("rtt") is not None:
        text = i18n.t("loadtest.chip.rtt", ms=_ms(sample["rtt"]))
        if baseline_rtt is not None:
            text += " · " + i18n.t("loadtest.live.base_rtt", ms=_ms(baseline_rtt))
        chips.append((text, "soft", i18n.t("loadtest.live.rtt_tip")))
    if sample.get("queue") is not None and sample["queue"] >= 0.1:
        chips.append((i18n.t("loadtest.live.queue", ms=f"{sample['queue']:.1f}"), "tier_warn",
                      i18n.t("loadtest.chip.queue_tip", ms=f"{sample['queue']:.2f}")))
    if sample.get("blocked_others") is not None:
        chips.append((i18n.t("loadtest.chip.blocked", count=sample["blocked_others"]), "soft",
                      i18n.t("loadtest.live.blocked_tip")))
    return chips


class LiveCard(QFrame):
    """도는 시험을 한눈에 - 2026-12-10 사용자 "바로바로 몇 프로 얼마의 부하, 지금 몇 코어 · 스레드
    테스트 중, 앞으로 몇 분 남음, 평균 부하치를 고려한 지금 부하의 수준, 몇 개의 파일 얼마의 용량을
    보는 데 얼마나 걸렸는지". 시작한 창에서 바로 멈춘다.

    윗줄: 상태 · 세기 · 동시 요청 · 몇 초째 · 단계 n/N · 남은 시간 · 멈춤
    둘째: 서버 CPU %(큰 글) · 막대(우리 · 남 · 여유) · 우리 코어 · load(평소의 몇 배) · 낮 · 밤 판정
    셋째: 이 단계에서 읽은 파일 · 폴더 · 용량 · 초당, 시험 전체 합, NFS 왕복 · 남 대기
    넷째: 전체 진행 막대와 %."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setProperty("hue", "scan")
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(6)
        title = QLabel(i18n.t("loadtest.live.title"))
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        self.state_chip = Chip("", "doing")
        self.step_chip = Chip("", "done")
        self.threads_chip = Chip("", "soft")
        self.time_chip = Chip("", "doing")
        self.count_chip = Chip("", "soft")
        self.count_chip.setToolTip(i18n.t("loadtest.live.count_tip"))
        self.left_chip = Chip("", "soft")
        self.left_chip.setToolTip(i18n.t("loadtest.live.left_tip"))
        for chip in (self.state_chip, self.step_chip, self.threads_chip, self.time_chip, self.count_chip,
                     self.left_chip):
            head.addWidget(chip)
        head.addStretch(1)
        self.stop_btn = QPushButton(i18n.t("loadtest.stop"))
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setIcon(icons.icon("stop", theme.DANGER))
        self.stop_btn.setToolTip(i18n.t("loadtest.live.stop_tip"))
        head.addWidget(self.stop_btn)
        box.addLayout(head)

        load = QHBoxLayout()
        load.setSpacing(8)
        cpu_caption = QLabel(i18n.t("loadtest.live.cpu_label"))
        cpu_caption.setObjectName("statLabel")
        load.addWidget(cpu_caption)
        self.cpu_value = QLabel("-")
        self.cpu_value.setObjectName("statValue")
        load.addWidget(self.cpu_value)
        self.bar = visuals.ShareStack()
        self.bar.setMinimumWidth(BAR_WIDTH)
        load.addWidget(self.bar, 1)
        self.waiting_chip = Chip(i18n.t("loadtest.live.first_values"), "unseen")
        load.addWidget(self.waiting_chip)
        self.ours_chip = Chip("", "change_up")
        self.load_chip = Chip("", "soft")
        self.level_chip = Chip("", "soft")
        for chip in (self.ours_chip, self.load_chip, self.level_chip):
            chip.setVisible(False)
            load.addWidget(chip)
        box.addLayout(load)

        read = QHBoxLayout()
        read.setSpacing(6)
        step_caption = QLabel(i18n.t("loadtest.live.step_heading"))
        step_caption.setObjectName("statLabel")
        read.addWidget(step_caption)
        self.seen = _ChipRow()
        read.addWidget(self.seen)
        total_caption = QLabel(i18n.t("loadtest.live.total_heading"))
        total_caption.setObjectName("statLabel")
        read.addWidget(total_caption)
        self.total_chip = Chip("", "soft")
        self.total_chip.setToolTip(i18n.t("loadtest.live.total_tip"))
        read.addWidget(self.total_chip)
        self.nfs = _ChipRow()
        read.addWidget(self.nfs)
        read.addStretch(1)
        box.addLayout(read)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        bottom.addWidget(self.progress, 1)
        self.pct_label = QLabel("0%")
        self.pct_label.setObjectName("muted")
        bottom.addWidget(self.pct_label)
        box.addLayout(bottom)
        self.setVisible(False)

    def set_state(self, text: str, kind: str, tip: str = "") -> None:
        self.state_chip.setText(text)
        self.state_chip.set_kind(kind)
        self.state_chip.setToolTip(tip)

    def show_step(self, step, index: int, total: int) -> None:
        self.step_chip.setText(step_label(step))
        self.step_chip.setToolTip(step_tip(step))
        self.threads_chip.setText(threads_text(step))
        self.threads_chip.setToolTip(i18n.t("loadtest.live.threads_tip", requests=step.lanes * step.workers,
                                            workers=step.workers) if step.lanes else step_tip(step))
        self.show_count(index, total)

    def show_count(self, index: int, total: int) -> None:
        self.count_chip.setText(i18n.t("loadtest.live.count", index=index, total=total))

    def show_sample(self, sample: dict, settings, usual_load=None, baseline_rtt=None) -> None:
        if not sample:
            return
        busy, cpus = sample.get("busy"), sample.get("cpu_count")
        parts = bar_parts(sample.get("ours"), sample.get("others"), cpus)
        self.bar.set_parts(parts, 1000)
        tip = ""
        if busy is not None:
            self.cpu_value.setText(f"{busy:.0f}%")
            ours = (sample.get("ours") or 0) / cpus if cpus else 0.0
            others = sample.get("others") or 0.0
            tip = i18n.t("loadtest.live.cpu_tip", cpus=cpus or "?", ours=f"{ours:.0f}", others=f"{others:.0f}",
                         idle=f"{max(0.0, 100.0 - busy):.0f}")
        self.cpu_value.setToolTip(tip)
        self.bar.setToolTip(tip)
        self.waiting_chip.setVisible(False)
        ours = sample.get("ours")
        if ours is not None:
            share = server_spec.machine_share(ours, cpus)
            self.ours_chip.setText(i18n.t("loadtest.live.ours", cores=f"{ours / 100:.1f}",
                                          pct=f"{share:.1f}" if share is not None else "?"))
            self.ours_chip.set_kind("tier_warn" if loadtest.heavy_for_day(ours, cpus) else "change_up")
            self.ours_chip.setToolTip(i18n.t("loadtest.live.ours_tip", top=f"{ours:.0f}",
                                             rank=sample.get("rank") or "?"))
        self.ours_chip.setVisible(ours is not None)
        for chip, spec in ((self.load_chip, load_chip(sample, usual_load)),
                           (self.level_chip, live_level(settings, sample))):
            if spec is not None:
                chip.setText(spec[0])
                chip.set_kind(spec[1])
                chip.setToolTip(spec[2])
            chip.setVisible(spec is not None)
        self.nfs.set_chips(nfs_chips(sample, baseline_rtt))
        self.updateGeometry()

    def show_seen(self, seen, elapsed: float) -> None:
        self.seen.set_chips(seen_chips(seen, elapsed) if seen is not None else [])

    def show_total(self, files: int, kb: int, elapsed: float) -> None:
        self.total_chip.setText(i18n.t("loadtest.live.total", files=f"{int(files):,}",
                                       size=formatting.format_kb(int(kb)), elapsed=duration_text(elapsed)))

    def show_progress(self, value: float, maximum: int) -> None:
        maximum = max(1, int(maximum))
        value = max(0, min(int(value), maximum))
        self.progress.setRange(0, maximum)
        self.progress.setValue(value)
        self.pct_label.setText(f"{value * 100 // maximum}%")
        self.left_chip.setText(left_text(maximum - value))

    def begin(self, total: int, maximum: int) -> None:
        """시작 - 갈래를 띄우는 동안부터 보인다."""

        self.set_state(i18n.t("loadtest.live.prepare"), "stale", i18n.t("loadtest.live.prepare_tip"))
        self.step_chip.setText(i18n.t("loadtest.step.base_label"))
        self.threads_chip.setText(i18n.t("loadtest.live.threads_base"))
        self.time_chip.setText(i18n.t("loadtest.live.since", seconds=0))
        self.show_count(0, total)
        self.cpu_value.setText("-")
        self.bar.set_parts([], 0)
        self.waiting_chip.setVisible(True)
        for chip in (self.ours_chip, self.load_chip, self.level_chip):
            chip.setVisible(False)
        self.seen.set_chips([])
        self.nfs.set_chips([])
        self.show_total(0, 0, 0)
        self.show_progress(0, maximum)
        for widget in (self.time_chip, self.left_chip, self.stop_btn):
            widget.setVisible(True)
        self.stop_btn.setEnabled(True)
        self.setVisible(True)
        self.updateGeometry()

    def finish(self, text: str, kind: str, done: bool) -> None:
        self.set_state(text, kind, text)
        for widget in (self.time_chip, self.left_chip, self.stop_btn):
            widget.setVisible(False)
        if done:
            self.progress.setValue(self.progress.maximum())
            self.pct_label.setText("100%")
        self.updateGeometry()


END_KINDS = {loadtest.END_DONE: "done", loadtest.END_BUSY: "tier_warn", loadtest.END_ERROR: "tier_alert"}


class _TestRunner(ThreadWorker):
    """시험 한 번을 작업 스레드에서 - 지나가는 것은 `event` 로, 끝은 `finished` 로."""

    THREAD_NAME = "smvwp-loadtest"
    event = pyqtSignal(str, object)

    def __init__(self, data_dir: Path, get_config, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._get_config = get_config
        self._test = None
        self._stop_asked = False
        self._test_lock = threading.Lock()

    def _work(self, seconds: int, deep: bool = False, make_way: bool = False):
        test = loadtest.LoadTest(self._data_dir, self._get_config(), step_seconds=seconds, deep=deep,
                                 make_way=make_way,
                                 on_event=lambda kind, payload: emit_safely(self, "event", kind, payload))
        with self._test_lock:
            self._test, asked = test, self._stop_asked
        if asked:
            test.request_stop()
        try:
            return test.run()
        finally:
            with self._test_lock:
                self._test, self._stop_asked = None, False

    def request_stop(self) -> None:
        with self._test_lock:
            test, self._stop_asked = self._test, True
        if test is not None:
            test.request_stop()


class LoadTestDialog(QDialog):
    def __init__(self, data_dir: Path, config: config_module.AppConfig, view_only: bool = False,
                 parent=None):
        super().__init__(parent)
        self._data_dir = Path(data_dir)
        self._config = config
        self._view_only = view_only
        # 세기 창에서 저장했나 - 닫힌 뒤 부하 창이 설정을 다시 읽는다.
        self.speed_changed = False
        self.result = None
        self._baseline_rtt = None
        self._elapsed_done = 0.0
        # '지금' 카드 - 지금 단계(`_phase`: kind · key · seconds · started · index), 평소 load(시험 전
        # 15분 평균), 끝난 단계들이 읽은 합과 지금 단계가 읽은 것
        self._clock = time.monotonic
        self._phase: Optional[dict] = None
        self._run_started = 0.0
        self._stop_asked_at: Optional[float] = None
        self._usual_load: Optional[float] = None
        self._done_files = 0
        self._done_kb = 0
        self._seen = (0, 0, 0)
        # 깊은 시험의 둘째 바퀴로 늘어난 단계 수 ('단계 n/N' 의 N)
        self._again = 0
        self.deep = False
        # 시작 단추가 '낮 스캔 멈추고 시작' 인가 - 매시 뜨는 낮 스캔이 쥐었을 때 (2026-12-13)
        self.make_way = False
        groups = loadtest.volume_groups(config)
        # 등록 계정의 한 바퀴 일감 - 단계마다 '한 바퀴 약 N시간' (`loadtest.workload`, 2026-12-16)
        try:
            self.work = loadtest.workload(self._data_dir, config)
        except Exception:  # 예상이 없어도 시험은 선다
            self.work = None
        self._night_hours = loadtest.window_hours(config.settings)
        self._volumes = len(groups)
        self._accounts = sum(len(items) for items in groups)
        self._steps = loadtest.plan_steps(config.settings, self._volumes)
        # 이 장비의 사양 - /proc · /sys 몇 개 (볼륨 묶기가 이미 계정 경로를 풀었다)
        self.spec = server_spec.read([path for items in groups for path in items])
        self.setWindowTitle(i18n.t("loadtest.title"))
        self.resize(1080, 720)

        self._runner = _TestRunner(self._data_dir, lambda: self._config, self)
        self._runner.event.connect(self._on_event)
        self._runner.finished.connect(self._on_done)
        self._runner.failed.connect(self._on_failed)
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(LIVE_TICK_MS)
        self._tick_timer.timeout.connect(self._tick)

        self._build_ui()
        self._refresh_start()
        last = loadtest.load_last(self._data_dir)
        if last is not None:
            self.show_result(last, last_run=True)

    # -- 화면 ---------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        facts = QHBoxLayout()
        facts.setSpacing(6)
        self.spec_chips: List[Chip] = []
        for index, (text, tip) in enumerate(spec_chips(self.spec)):
            chip = Chip(text, "done" if index == 0 else "soft")
            chip.setToolTip(tip)
            self.spec_chips.append(chip)
        self.volumes_chip = Chip(i18n.t("loadtest.chip.volumes", volumes=self._volumes,
                                        accounts=self._accounts), "soft")
        self.volumes_chip.setToolTip(i18n.t("loadtest.chip.volumes_tip"))
        self.plan_chip = Chip("", "soft")
        for chip in self.spec_chips + [self.volumes_chip, self.plan_chip]:
            facts.addWidget(chip)
        facts.addStretch(1)
        self.mode_combo = QComboBox()
        for mode in MODES:
            self.mode_combo.addItem(i18n.t(f"loadtest.mode.{mode}"), mode)
            self.mode_combo.setItemData(self.mode_combo.count() - 1, i18n.t(f"loadtest.mode.{mode}_tip"),
                                        Qt.ToolTipRole)
        self.mode_combo.setToolTip(i18n.t("loadtest.mode.tip"))
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        facts.addWidget(self.mode_combo)
        facts.addWidget(QLabel(i18n.t("loadtest.seconds_label")))
        self.seconds_combo = QComboBox()
        for seconds in loadtest.STEP_SECONDS_CHOICES:
            self.seconds_combo.addItem(i18n.t("loadtest.seconds", n=seconds), seconds)
        self.seconds_combo.setCurrentIndex(loadtest.STEP_SECONDS_CHOICES.index(loadtest.DEFAULT_STEP_SECONDS))
        self.seconds_combo.currentIndexChanged.connect(self._show_plan)
        facts.addWidget(self.seconds_combo)
        self.start_btn = QPushButton(i18n.t("loadtest.start"))
        self.start_btn.setObjectName("primary")
        self.start_btn.setIcon(icons.icon("gauge", theme.ON_ACCENT))
        self.start_btn.setToolTip(i18n.t("loadtest.view_only") if self._view_only
                                  else i18n.t("loadtest.start_tip"))
        self.start_btn.setEnabled(not self._view_only and bool(self._volumes))
        self.start_btn.clicked.connect(self.start)
        facts.addWidget(self.start_btn)
        root.addLayout(facts)

        # 지금 - 도는 동안 맨 위에서 바로바로 (멈춤도 여기)
        self.live = LiveCard()
        self.stop_btn = self.live.stop_btn
        self.stop_btn.clicked.connect(self.stop)
        self.progress = self.live.progress
        root.addWidget(self.live)

        card = QFrame()
        card.setObjectName("card")
        rows = QVBoxLayout(card)
        rows.setContentsMargins(14, 12, 14, 12)
        rows.setSpacing(7)
        rows.addStretch(1)
        self._rows_box = rows
        self.rows: Dict[str, StepRow] = {}
        # 단계가 많으면(깊은 시험) 카드 안에서 스크롤 - 창이 1080 화면을 넘지 않게.
        # 옆으로도 - 문제 알약이 대여섯 붙은 줄은 창보다 길어 끝(상태 알약까지)이 잘렸다
        # (2026-12-15 실기). 옆 스크롤바가 뜨고 지는 것은 `_fit_rows` 가 높이에 넣는다.
        self.rows_scroll = QScrollArea()
        self.rows_scroll.setWidgetResizable(True)
        self.rows_scroll.setFrameShape(QFrame.NoFrame)
        self.rows_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.rows_scroll.horizontalScrollBar().installEventFilter(self)
        self.rows_scroll.setWidget(card)
        self._rows_card = card
        for step in self._steps:
            self._add_row(step)
        root.addWidget(self.rows_scroll)

        best_head = QHBoxLayout()
        best_head.setSpacing(6)
        best_title = QLabel(i18n.t("loadtest.best.title"))
        best_title.setObjectName("statLabel")
        best_title.setToolTip(i18n.t("loadtest.best.title_tip"))
        best_head.addWidget(best_title)
        best_head.addStretch(1)
        self.apply_btn = QPushButton(i18n.t("loadtest.pick.apply"))
        self.apply_btn.setToolTip(i18n.t("loadtest.pick.apply_tip"))
        self.apply_btn.clicked.connect(self.open_speed)
        best_head.addWidget(self.apply_btn)
        root.addLayout(best_head)
        best_card = QFrame()
        best_card.setObjectName("card")
        best_box = QVBoxLayout(best_card)
        best_box.setContentsMargins(14, 10, 14, 10)
        best_box.setSpacing(6)
        self.best_rows: Dict[str, BestRow] = {}
        for period in loadtest.PERIODS:
            self.best_rows[period] = BestRow(period)
            best_box.addWidget(self.best_rows[period])
        root.addWidget(best_card)
        self.day_chip = self.best_rows["day"].key_chip
        self.night_chip = self.best_rows["night"].key_chip
        self.weekend_chip = self.best_rows["weekend"].key_chip

        code_head = QLabel(i18n.t("loadtest.code"))
        code_head.setObjectName("statLabel")
        code_head.setToolTip(i18n.t("loadtest.code_tip"))
        self.code_head = code_head
        root.addWidget(code_head)
        code_row = QHBoxLayout()
        code_row.setSpacing(8)
        code_box = QVBoxLayout()
        code_box.setSpacing(4)
        self.code_lines: List[QLineEdit] = []
        family = code_family()
        for _ in range(CODE_LINES):
            line = QLineEdit()
            line.setReadOnly(True)
            line.setObjectName("commandBox")
            line.setStyleSheet(f'font-family: "{family}"; font-size: {theme.FONT_CAPTION + 1}px;')
            line.setToolTip(i18n.t("loadtest.code_tip"))
            code_box.addWidget(line)
            self.code_lines.append(line)
        code_row.addLayout(code_box, 1)
        self.copy_btn = QPushButton(i18n.t("loadtest.copy"))
        self.copy_btn.setIcon(icons.icon("copy", theme.TEXT_MUTED))
        self.copy_btn.clicked.connect(self.copy_code)
        # 자세히 - 코드 세 줄이 줄인 숫자까지 단계마다 이름을 붙여 (`TestResult.detail_lines`)
        self.detail_btn = QPushButton(i18n.t("loadtest.detail"))
        self.detail_btn.setIcon(icons.icon("copy", theme.TEXT_MUTED))
        self.detail_btn.setToolTip(i18n.t("loadtest.detail_tip"))
        self.detail_btn.clicked.connect(self.copy_detail)
        self.detail_btn.setVisible(False)       # 결과가 있어야 (`_show_result`)
        buttons = QVBoxLayout()
        buttons.setSpacing(4)
        buttons.addWidget(self.copy_btn)
        buttons.addWidget(self.detail_btn)
        buttons.addStretch(1)
        code_row.addLayout(buttons)
        root.addLayout(code_row)

        bottom = QHBoxLayout()
        self.note = QLabel()
        self.note.setObjectName("faint")
        bottom.addWidget(self.note, 1)
        close = QPushButton(i18n.t("common.close"))
        close.clicked.connect(self.reject)
        bottom.addWidget(close)
        root.addLayout(bottom)
        root.addStretch(1)

        if self._view_only:
            self.note.setText(i18n.t("loadtest.view_only"))
        elif not self._volumes:
            self.note.setText(i18n.t("loadtest.no_accounts"))
        self._show_plan()
        self._show_picks(None)

    def _add_row(self, step) -> "StepRow":
        row = StepRow(step)
        self.rows[step.key] = row
        self._rows_box.insertWidget(self._rows_box.count() - 1, row)    # 맨 끝 늘림 앞에
        self._fit_rows()
        return row

    def _fit_rows(self) -> None:
        """단계 줄 카드 높이 - 다 보이면 그만큼, 많으면 `ROWS_MAX_HEIGHT` 에서 스크롤.

        옆 스크롤바가 떠 있으면 그 두께를 더한다 - 안 더하면 바가 마지막 줄을 덮고, 그
        몇 픽셀 때문에 위아래 스크롤바까지 생긴다."""

        self._rows_card.adjustSize()
        wanted = self._rows_card.sizeHint().height() + 2
        bar = self.rows_scroll.horizontalScrollBar()
        across = bar.sizeHint().height() if bar.isVisibleTo(self.rows_scroll) else 0
        self.rows_scroll.setFixedHeight(min(wanted, ROWS_MAX_HEIGHT) + across)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt 규약
        if (watched is self.rows_scroll.horizontalScrollBar()
                and event.type() in (QEvent.Show, QEvent.Hide)):
            self._fit_rows()
        return super().eventFilter(watched, event)

    def _mode_changed(self) -> None:
        """빠른 · 깊은 - 단계 줄을 새로 세운다. 깊은 시험은 단계마다 90초로 (오래 걸려도 좋다는 시험)."""

        if self._runner.is_running():
            return
        self.deep = self.mode_combo.currentData() == "deep"
        self._steps = loadtest.plan_steps(self._config.settings, self._volumes, deep=self.deep)
        for key in list(self.rows):
            row = self.rows.pop(key)
            self._rows_box.removeWidget(row)
            row.hide()
            row.setParent(None)
            row.deleteLater()
        for step in self._steps:
            self._add_row(step)
        wanted = loadtest.DEEP_STEP_SECONDS if self.deep else loadtest.DEFAULT_STEP_SECONDS
        index = self.seconds_combo.findData(wanted)
        if index >= 0:
            self.seconds_combo.setCurrentIndex(index)
        self._show_plan()

    def _drop_added_rows(self) -> None:
        """지난 시험이 보탠 볼륨 늘리기 줄을 걷어 낸다 (다시 걸 때)."""

        planned = {step.key for step in self._steps}
        for key in [key for key in self.rows if key not in planned]:
            row = self.rows.pop(key)
            self._rows_box.removeWidget(row)
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self._fit_rows()

    def _rest_seconds(self) -> int:
        return loadtest.DEEP_REST_SECONDS if self.deep else loadtest.REST_SECONDS

    def _rounds(self) -> int:
        return loadtest.DEEP_ROUNDS if self.deep else 1

    def _extra_steps(self) -> int:
        return len(loadtest.limit_counts(self._volumes) if self.deep else loadtest.lane_counts(self._volumes))

    def _estimate(self, seconds: int, extra: int = 0) -> int:
        return loadtest.estimate_seconds(self._steps, seconds, extra, self._rest_seconds(), self._rounds())

    def _show_plan(self) -> None:
        seconds = int(self.seconds_combo.currentData() or loadtest.DEFAULT_STEP_SECONDS)
        total = self._estimate(seconds)
        extra = self._extra_steps()
        if self.deep:
            longest = self._estimate(seconds, extra)
            self.plan_chip.setText(i18n.t("loadtest.chip.plan_deep", count=len(self._steps) - 1,
                                          rounds=self._rounds(), extra=extra,
                                          low=max(1, round(total / 60)), high=max(1, round(longest / 60))))
            self.plan_chip.setToolTip(i18n.t("loadtest.chip.plan_deep_tip", base=loadtest.base_seconds(seconds),
                                             seconds=seconds, rest=self._rest_seconds(), rounds=self._rounds()))
            return
        if extra:
            longest = loadtest.estimate_seconds(self._steps, seconds, extra)
            self.plan_chip.setText(i18n.t("loadtest.chip.plan_range", count=len(self._steps) - 1, extra=extra,
                                          low=max(1, round(total / 60)), high=max(1, round(longest / 60))))
        else:
            self.plan_chip.setText(i18n.t("loadtest.chip.plan", count=len(self._steps) - 1,
                                          minutes=max(1, round(total / 60))))
        self.plan_chip.setToolTip(i18n.t("loadtest.chip.plan_tip", base=loadtest.base_seconds(seconds),
                                         seconds=seconds, rest=loadtest.REST_SECONDS))

    def _show_picks(self, result) -> None:
        """낮 · 평일 밤 · 주말 베스트 수치 (`loadtest.best_values`)."""

        bests = {best.period: best for best in loadtest.best_values(result)} if result is not None else {}
        cpus = loadtest.result_cpus(result)
        for period, row in self.best_rows.items():
            best = bests.get(period)
            row.set_best(best, cpus, self._passing(best.step) if best is not None and best.step else None)
        self.apply_btn.setEnabled(bool(loadtest.setting_values(result)) and not self._view_only)

    def show_result(self, result, last_run: bool = False) -> None:
        """끝난 시험 (방금 것이든 파일에 남은 지난 것이든) 을 줄마다."""

        self.result = result
        self._baseline_rtt = result.baseline.rtt if result.baseline is not None else None
        if result.baseline is not None and "base" in self.rows:
            self.rows["base"].set_result(result.baseline)
        done = {step.key for step in result.steps}
        self._drop_added_rows()
        for step in result.steps:
            if step.key not in self.rows:
                self._add_row(step)
            if step.key in self.rows:
                self.rows[step.key].set_result(step, self._baseline_rtt, self._passing(step))
        for key, row in self.rows.items():
            if key != "base" and key not in done and (key in result.skipped or not last_run):
                row.set_skipped()
        lines = result.code_lines()
        for index, edit in enumerate(self.code_lines):
            edit.setText(lines[index] if index < len(lines) else "")
            edit.setCursorPosition(0)
            edit.setVisible(index < len(lines))
        self.code_head.setVisible(True)
        self.copy_btn.setVisible(True)
        self.detail_btn.setVisible(True)
        self.detail_btn.setText(i18n.t("loadtest.detail"))
        self._show_picks(result)
        if last_run:
            when = formatting.local_minute_text(result.finished_at or result.started_at)
            self.note.setText(i18n.t("loadtest.last", when=when, host=result.host or "?") + " · "
                              + end_text(result))
        else:
            self.note.setText(end_text(result))

    # -- 걸기 ---------------------------------------------------------
    def _scan_holder(self):
        """(잠겼나, 잠금 정보) - 정보는 못 읽으면 None."""

        try:
            if not scan_lock.is_locked(self._data_dir):
                return False, None
            return True, scan_lock.read_lock(self._data_dir)
        except OSError:
            return False, None

    def _refresh_start(self):
        """시작 단추의 말을 지금 잠금에 맞춘다 - 매시 뜨는 낮 스캔이 쥐었으면 '낮 스캔 멈추고 시작'.
        (잠겼나, 낮 스캔인가)."""

        locked, info = self._scan_holder()
        day = locked and loadtest.yields(info)
        self.make_way = day
        if day:
            self.start_btn.setText(i18n.t("loadtest.start_make_way"))
            self.start_btn.setToolTip(i18n.t("loadtest.start_make_way_tip", run=info.run_id[:8]))
        else:
            self.start_btn.setText(i18n.t("loadtest.start"))
            self.start_btn.setToolTip(i18n.t("loadtest.view_only") if self._view_only
                                      else i18n.t("loadtest.start_tip"))
        return locked, day

    def start(self) -> None:
        if self._view_only or self._runner.is_running():
            return
        promised = self.make_way
        locked, day = self._refresh_start()
        if locked and not day:
            self.note.setText(i18n.t("loadtest.scan_running"))
            return
        if day and not promised:
            # 단추가 '시작' 이던 사이 낮 스캔이 떴다 - 멈출지는 한 번 더 눌러 정하게
            self.note.setText(i18n.t("loadtest.day_scan_note"))
            return
        self._drop_added_rows()
        for row in self.rows.values():
            row.reset()
        # 코드 칸은 끝난 뒤에 - 도는 동안 비워 접어 두고 그 자리를 '지금' 카드에 준다 (1080 화면)
        for edit in self.code_lines:
            edit.clear()
            edit.setVisible(False)
        self.code_head.setVisible(False)
        self.copy_btn.setVisible(False)
        self.detail_btn.setVisible(False)
        self.result = None
        self._baseline_rtt = None
        self._show_picks(None)
        seconds = int(self.seconds_combo.currentData() or loadtest.DEFAULT_STEP_SECONDS)
        self._elapsed_done = 0.0
        self._again = 0
        self._run_started = self._clock()
        self._phase = {"kind": "prepare", "key": "base", "seconds": 0.0, "started": self._run_started,
                       "index": 0}
        self._stop_asked_at = None
        self._usual_load = None
        self._done_files = self._done_kb = 0
        self._seen = (0, 0, 0)
        self.live.begin(self._total_steps(), self._estimate(seconds, self._extra_steps()))
        self.start_btn.setEnabled(False)
        self.seconds_combo.setEnabled(False)
        self.mode_combo.setEnabled(False)
        self.note.setText(i18n.t("loadtest.running"))
        self._runner.start(seconds, self.deep, day)
        self._tick_timer.start()

    def stop(self) -> None:
        self._runner.request_stop()
        self.stop_btn.setEnabled(False)
        self._stop_asked_at = self._clock()
        self.live.set_state(i18n.t("loadtest.live.stopping"), "stale", i18n.t("loadtest.live.stopping_tip"))
        self.note.setText(i18n.t("loadtest.stopping"))
        self._tick()

    def _total_steps(self) -> int:
        return max(0, len(self.rows) - 1) + self._again

    # -- 지금 카드 ------------------------------------------------------
    def _close_phase(self) -> None:
        """지금 단계(쉼 · 걸기)를 닫는다 - 진행에 정해진 초까지만 더한다 (어림한 전체와 맞게)."""

        phase, self._phase = self._phase, None
        if phase is not None and phase["kind"] in ("rest", "measure"):
            self._elapsed_done += min(phase["seconds"], max(0.0, self._clock() - phase["started"]))

    def _open_phase(self, payload: dict) -> None:
        self._close_phase()
        kind, key = payload.get("phase", ""), payload.get("key")
        self._phase = {"kind": kind, "key": key, "seconds": float(payload.get("seconds") or 0),
                       "started": self._clock(), "index": int(payload.get("index") or 0)}
        row = self.rows.get(key)
        if row is not None:
            self.live.show_step(row.step, self._phase["index"], self._total_steps())
            if kind in ("rest", "measure"):
                self.rows_scroll.ensureWidgetVisible(row, 0, 8)
        if self._stop_asked_at is not None:
            return
        if kind == "rest":
            self.live.set_state(i18n.t("loadtest.live.rest"), "stale", i18n.t("loadtest.live.rest_tip"))
        elif kind == "yield":
            self.live.set_state(i18n.t("loadtest.live.yield"), "stale", i18n.t("loadtest.live.yield_tip"))
        elif kind == "prepare":
            self.live.set_state(i18n.t("loadtest.live.prepare"), "stale", i18n.t("loadtest.live.prepare_tip"))
        elif key == "base":
            self.live.set_state(i18n.t("loadtest.live.base"), "doing", i18n.t("loadtest.live.base_tip"))
        else:
            self.live.set_state(i18n.t("loadtest.live.measure"), "doing", "")
        if kind == "measure":
            self._seen = (0, 0, 0)
            self.live.show_seen(None, 0)

    def _tick(self) -> None:
        """1초마다 - 몇 초째 · 남은 시간 · 진행 · 시험 전체 합이 움직이게 (3초마다 오는 값을 기다리지 않고)."""

        now = self._clock()
        value = self._elapsed_done
        phase = self._phase
        if phase is not None:
            since = max(0.0, now - phase["started"])
            if phase["kind"] in ("rest", "measure"):
                value += min(phase["seconds"], since)
            if self._stop_asked_at is not None:
                text = i18n.t("loadtest.live.since", seconds=int(now - self._stop_asked_at))
            elif phase["kind"] == "rest":
                text = i18n.t("loadtest.live.rest_time", left=max(0, int(round(phase["seconds"] - since))))
            elif phase["kind"] == "measure":
                text = i18n.t("loadtest.state.running", elapsed=int(since), seconds=int(phase["seconds"]))
            else:
                text = i18n.t("loadtest.live.since", seconds=int(since))
            self.live.time_chip.setText(text)
        self.live.show_progress(value, self.live.progress.maximum())
        self.live.show_total(self._done_files + self._seen[0], self._done_kb + self._seen[2],
                             now - self._run_started)

    def _on_event(self, kind: str, payload) -> None:
        payload = payload or {}
        key = payload.get("key")
        row = self.rows.get(key) if key else None
        if kind == "added":
            step = payload.get("step")
            if step is not None and step.key not in self.rows:
                self._add_row(step)
            self.live.show_count(int(payload.get("index") or 0), self._total_steps())
            return
        if kind == "yield":
            # 낮 스캔이 잠금을 놓고 마무리 중 (멈춤을 눌렀으면 그 말을 덮지 않는다)
            if payload.get("state") == loadtest.YIELD_FINISHING and self._stop_asked_at is None:
                self.live.set_state(i18n.t("loadtest.live.yield_finishing"), "stale",
                                    i18n.t("loadtest.live.yield_finishing_tip"))
            return
        if kind == "round":
            # 깊은 시험의 둘째 바퀴 - 같은 줄들을 한 번 더 (줄은 그대로, 단계 수만 는다)
            self._again += len(payload.get("steps") or [])
            self.live.show_count(int(payload.get("index") or 0), self._total_steps())
            return
        if kind == "phase":
            if row is not None:
                row.set_phase(payload.get("phase", ""), payload.get("seconds") or 0)
            self._open_phase(payload)
        elif kind == "sample":
            sample = payload.get("sample") or {}
            if row is not None:
                row.set_live(sample, payload.get("elapsed") or 0, payload.get("seconds") or 0, self._baseline_rtt)
            phase = self._phase
            if phase is not None and phase["kind"] == "measure" and phase["key"] == key:
                # 시험의 시계에 맞춘다 - 창의 1초 시계가 밀려도 3초마다 바로잡힌다
                phase["started"] = self._clock() - float(payload.get("elapsed") or 0)
            if self._usual_load is None and sample.get("load15") is not None:
                self._usual_load = sample["load15"]
            self.live.show_sample(sample, self._config.settings, self._usual_load, self._baseline_rtt)
            if payload.get("seen") is not None:
                self._seen = tuple(int(value) for value in payload["seen"])
                self.live.show_seen(self._seen, float(payload.get("elapsed") or 0))
            self._tick()
        elif kind == "step":
            step = payload.get("step")
            if step is None:
                return
            if step.key == "base":
                self._baseline_rtt = step.rtt
            target = self.rows.get(step.key)
            if target is not None:
                target.set_result(step, self._baseline_rtt, self._passing(step))
            if self._phase is not None and self._phase.get("key") == step.key:
                self._close_phase()
            self._done_files += int(getattr(step, "files", 0) or 0)
            self._done_kb += int(getattr(step, "kb", 0) or 0)
            self._seen = (0, 0, 0)
            self._tick()

    def _finish_run(self) -> None:
        self._tick_timer.stop()
        self._close_phase()
        self._refresh_start()
        self.start_btn.setEnabled(not self._view_only and bool(self._volumes))
        self.seconds_combo.setEnabled(True)
        self.mode_combo.setEnabled(True)
        self.stop_btn.setEnabled(False)

    def _on_done(self, result) -> None:
        self._finish_run()
        if result is None:
            self.live.finish(i18n.t("loadtest.end.stopped", count=0), "stale", done=False)
            return
        self.show_result(result)
        self.live.finish(end_text(result), END_KINDS.get(result.end, "stale"),
                         done=result.end in (loadtest.END_DONE, loadtest.END_BUSY))
        self._tick_total_only()
        # 피드백 코드로도 - 터미널에 띠, 오류 보고 파일에 한 줄, 창을 닫을 때 다시 (2026-12-09).
        feedback.note_codes(i18n.t("loadtest.band_title"), result.code_lines())

    def _tick_total_only(self) -> None:
        self.live.show_total(self._done_files, self._done_kb, self._clock() - self._run_started)

    def _on_failed(self, message: str) -> None:
        self._finish_run()
        text = i18n.t("loadtest.end.error", message=message)
        self.live.finish(text, "tier_alert", done=False)
        self.note.setText(text)

    def _passing(self, step) -> Optional[tuple]:
        return pass_chip(step, self.work, self._night_hours)

    def copy_code(self) -> None:
        text = "\n".join(edit.text() for edit in self.code_lines if edit.text())
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.copy_btn.setText(i18n.t("loadtest.copied"))

    def copy_detail(self) -> None:
        if self.result is None:
            return
        lines = self.result.detail_lines(work=self.work, night_hours=self._night_hours)
        QApplication.clipboard().setText("\n".join(lines))
        self.detail_btn.setText(i18n.t("loadtest.detail_copied", lines=len(lines)))

    def suggested_values(self) -> Dict[str, int]:
        """추천을 세기 창 칸으로 - 밤 추천은 주말 밤에도 (계정 안 동시가 밤 · 주말이 같은 칸이라)."""

        return loadtest.setting_values(self.result)

    def open_speed(self) -> None:
        from .speed_dialog import SpeedDialog

        dialog = SpeedDialog(self._data_dir, view_only=self._view_only, parent=self,
                             suggested=self.suggested_values())
        if dialogs.run(dialog):
            self.speed_changed = True
            self._config = config_module.load_config(self._data_dir)
            self._show_picks(self.result)

    def done(self, result) -> None:  # noqa: D401 - Qt 이름
        # 도는 중에 닫으면 멈춘다 - 갈래 프로세스는 시험이 정리한다 (`LoadTest.run` 의 finally).
        if self._runner.is_running():
            self._runner.request_stop()
        super().done(result)
