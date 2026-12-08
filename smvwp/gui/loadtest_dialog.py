"""부하 시험 창 - 서버 부하 창의 '부하 시험' 단추가 연다 (`smvwp.loadtest`).

2026-12-09 "우리가 제공하는 부하 세기를 실기에서 걸어 보고, 얼마나 부하가 가는지, 낮과 밤을
어느 세기로 해야 하는지, 실제 점유율에 어떤 문제가 생기는지 보는 모드 - 피드백 코드로도".

위: 이 장비 알약(코어 · 볼륨 · 엔진 · 단계와 걸리는 시간), 단계마다 몇 초, 시작 · 멈춤, 전체 진행.
가운데: 단계마다 한 줄 - 세기 알약, 서버 CPU 막대(우리 · 남 · 여유), 처리량 · 우리 CPU · top 순위 ·
몫 · NFS 왕복 · 남 대기 알약, 낮 · 밤 판정, 문제 알약. 도는 단계는 3초마다 채워진다.
아래: 낮 · 평일 밤 · 주말 베스트 수치(세기 창 칸과 값, 지금 설정의 몇 배, 서버의 몇 %)와 '세기 창에
채워 열기', 피드백 코드 세 줄(SM T…)과 복사. 볼륨 늘리기 단계는 시험이 정하는 대로 줄이 늘어난다.
글은 알약에, 설명은 툴팁에 (글자 벽을 만들지 않는다).
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Dict, List, Optional

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtGui import QFontDatabase
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import config as config_module
from .. import feedback, formatting, i18n, loadtest, scan_lock, server_spec
from ..scheduler import ThreadWorker, emit_safely
from . import icons, theme, visuals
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


def code_family(families: Optional[List[str]] = None) -> str:
    available = set(QFontDatabase().families() if families is None else families)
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
    return i18n.t("loadtest.step.tip", lanes=step.lanes, workers=step.workers,
                  requests=step.lanes * step.workers)


def bar_parts(ours, others, cpus) -> list:
    """서버 CPU 전체(1000 = 100%) 가운데 우리 · 남 - 나머지는 여유 (`now_strip.share_parts` 와 같은 꼴)."""

    if not cpus or ours is None or others is None:
        return []
    mine = ours / cpus
    idle = max(0.0, 100.0 - mine - others)
    tip = i18n.t("loadtest.bar.tip", ours=f"{mine:.0f}", others=f"{others:.0f}", idle=f"{idle:.0f}")
    return [(int(round(mine * 10)), "accent", tip), (int(round(others * 10)), "neutral", tip)]


def value_chips(values: dict, baseline_rtt=None) -> List[tuple]:
    """(글, 알약 종류, 툴팁) - 몇 초마다 잰 한 벌(`loadtest.Meter`)이든 단계 평균이든 같은 꼴로."""

    chips = []
    if values.get("rate") is not None:
        chips.append((i18n.t("loadtest.chip.rate", rate=_count(values["rate"])), "done",
                      i18n.t("loadtest.chip.rate_tip")))
    ours = values.get("ours")
    if ours is not None:
        tip = i18n.t("loadtest.chip.ours_tip", peak=_pct(values.get("ours_peak", ours)))
        machine = server_spec.machine_share(ours, values.get("cpu_count"))
        if machine is not None:
            tip += "\n" + i18n.t("loadtest.chip.ours_machine", cores=f"{ours / 100:.1f}",
                                  cpus=values.get("cpu_count"), pct=f"{machine:.1f}")
        chips.append((i18n.t("loadtest.chip.ours", pct=_pct(ours)),
                      "tier_warn" if ours > loadtest.DAY_MAX_OURS_PERCENT else "change_up", tip))
    # top 순위와 쓰이는 CPU 중 몫은 한 알약 - 줄이 1080 폭을 넘지 않게. 남 CPU 는 막대에.
    rank, share = values.get("rank"), values.get("share")
    if rank:
        text = i18n.t("loadtest.chip.rank", rank=rank)
        if share is not None:
            text += " · " + i18n.t("loadtest.chip.share", pct=_pct(share))
        chips.append((text, "change_up" if rank <= 3 else "soft",
                      i18n.t("loadtest.chip.rank_tip") + "\n" + i18n.t("loadtest.chip.share_tip")))
    if values.get("rtt") is not None:
        chips.append((i18n.t("loadtest.chip.rtt", ms=_ms(values["rtt"])), "soft",
                      i18n.t("loadtest.chip.rtt_tip", peak=_ms(values.get("rtt_peak", values["rtt"])),
                             base=_ms(baseline_rtt))))
    blocked = values.get("blocked")
    if blocked is not None:
        chips.append((i18n.t("loadtest.chip.blocked", count=f"{blocked:.0f}" if blocked == int(blocked)
                             else f"{blocked:.1f}"), "soft",
                      i18n.t("loadtest.chip.blocked_tip", peak=values.get("blocked_peak", blocked))))
    return chips


def sample_values(sample: dict) -> dict:
    return {"ours": sample.get("ours"), "rank": sample.get("rank"), "share": sample.get("share"),
            "others": sample.get("others"), "rtt": sample.get("rtt"),
            "blocked": sample.get("blocked_others"), "cpu_count": sample.get("cpu_count")}


def result_values(step) -> dict:
    return {"rate": step.rate if step.lanes else None, "ours": step.ours, "ours_peak": step.ours_peak,
            "rank": step.rank if step.lanes else None, "share": step.share if step.lanes else None,
            "others": step.others, "rtt": step.rtt, "rtt_peak": step.rtt_peak,
            "blocked": step.blocked, "blocked_peak": step.blocked_peak, "cpu_count": step.cpu_count}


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


def problem_chips(problems: str) -> List[tuple]:
    return [(i18n.t(f"loadtest.problem.{letter}"), "tier_alert" if letter in "rdcm" else "stale",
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


def best_chips(best, cpus=None) -> List[tuple]:
    """(글, 알약 종류, 툴팁) - 설정 칸과 값, 빠르기, 지금 설정과 견줌, 우리 몫, NFS."""

    step = best.step
    now = best.current_key.replace("x", "×") if best.current_key else "?"
    chips = [(i18n.t("loadtest.best.setting", name=i18n.t(f"speed.field.{key}"), value=value), "done",
              i18n.t(f"speed.field.{key}.tip")) for key, value in best.values().items()]
    if step.rate is not None:
        chips.append((i18n.t("loadtest.chip.rate", rate=_count(step.rate)), "soft", i18n.t("loadtest.chip.rate_tip")))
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
        chips.append((text, "tier_warn" if step.ours > loadtest.DAY_MAX_OURS_PERCENT else "change_up",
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

    def set_best(self, best, cpus=None) -> None:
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
            self.values.set_chips(best_chips(best, cpus))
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

    def set_result(self, step, baseline_rtt=None) -> None:
        self._set_state("done", "", "soft")
        self.bar.set_parts(bar_parts(step.ours, step.others, step.cpu_count), 1000)
        self.bar.setToolTip(self.bar.parts()[0][2] if self.bar.parts() else "")
        self.values.set_chips(value_chips(result_values(step), baseline_rtt))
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

    def _work(self, seconds: int):
        test = loadtest.LoadTest(self._data_dir, self._get_config(), step_seconds=seconds,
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
        groups = loadtest.volume_groups(config)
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

        self._build_ui()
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
        self.stop_btn = QPushButton(i18n.t("loadtest.stop"))
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        facts.addWidget(self.stop_btn)
        root.addLayout(facts)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        card = QFrame()
        card.setObjectName("card")
        rows = QVBoxLayout(card)
        rows.setContentsMargins(14, 12, 14, 12)
        rows.setSpacing(7)
        self._rows_box = rows
        self.rows: Dict[str, StepRow] = {}
        for step in self._steps:
            self._add_row(step)
        root.addWidget(card)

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
        code_row.addWidget(self.copy_btn)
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
        self._rows_box.addWidget(row)
        return row

    def _drop_added_rows(self) -> None:
        """지난 시험이 보탠 볼륨 늘리기 줄을 걷어 낸다 (다시 걸 때)."""

        planned = {step.key for step in self._steps}
        for key in [key for key in self.rows if key not in planned]:
            row = self.rows.pop(key)
            self._rows_box.removeWidget(row)
            row.hide()
            row.setParent(None)
            row.deleteLater()

    def _show_plan(self) -> None:
        seconds = int(self.seconds_combo.currentData() or loadtest.DEFAULT_STEP_SECONDS)
        total = loadtest.estimate_seconds(self._steps, seconds)
        extra = len(loadtest.lane_counts(self._volumes))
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
            row.set_best(bests.get(period), cpus)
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
                self.rows[step.key].set_result(step, self._baseline_rtt)
        for key, row in self.rows.items():
            if key != "base" and key not in done and (key in result.skipped or not last_run):
                row.set_skipped()
        lines = result.code_lines()
        for index, edit in enumerate(self.code_lines):
            edit.setText(lines[index] if index < len(lines) else "")
            edit.setCursorPosition(0)
            edit.setVisible(index < len(lines))
        self._show_picks(result)
        if last_run:
            when = formatting.local_minute_text(result.finished_at or result.started_at)
            self.note.setText(i18n.t("loadtest.last", when=when, host=result.host or "?") + " · "
                              + end_text(result))
        else:
            self.note.setText(end_text(result))

    # -- 걸기 ---------------------------------------------------------
    def start(self) -> None:
        if self._view_only or self._runner.is_running():
            return
        try:
            locked = scan_lock.is_locked(self._data_dir)
        except OSError:
            locked = False
        if locked:
            self.note.setText(i18n.t("loadtest.scan_running"))
            return
        self._drop_added_rows()
        for row in self.rows.values():
            row.reset()
        for edit in self.code_lines:
            edit.clear()
        self.result = None
        self._baseline_rtt = None
        self._show_picks(None)
        seconds = int(self.seconds_combo.currentData() or loadtest.DEFAULT_STEP_SECONDS)
        self.progress.setRange(0, max(1, loadtest.estimate_seconds(
            self._steps, seconds, len(loadtest.lane_counts(self._volumes)))))
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self._elapsed_done = 0.0
        self.start_btn.setEnabled(False)
        self.seconds_combo.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.note.setText(i18n.t("loadtest.running"))
        self._runner.start(seconds)

    def stop(self) -> None:
        self._runner.request_stop()
        self.stop_btn.setEnabled(False)
        self.note.setText(i18n.t("loadtest.stopping"))

    def _on_event(self, kind: str, payload) -> None:
        payload = payload or {}
        key = payload.get("key")
        row = self.rows.get(key) if key else None
        if kind == "added":
            step = payload.get("step")
            if step is not None and step.key not in self.rows:
                self._add_row(step)
            return
        if kind == "phase" and row is not None:
            row.set_phase(payload.get("phase", ""), payload.get("seconds") or 0)
            if payload.get("phase") == "rest":
                self._elapsed_done += float(payload.get("seconds") or 0)
                self.progress.setValue(int(self._elapsed_done))
        elif kind == "sample" and row is not None:
            row.set_live(payload.get("sample") or {}, payload.get("elapsed") or 0,
                         payload.get("seconds") or 0, self._baseline_rtt)
            self.progress.setValue(int(self._elapsed_done + float(payload.get("elapsed") or 0)))
        elif kind == "step":
            step = payload.get("step")
            if step is None:
                return
            if step.key == "base":
                self._baseline_rtt = step.rtt
            target = self.rows.get(step.key)
            if target is not None:
                target.set_result(step, self._baseline_rtt)
            self._elapsed_done += float(step.seconds or 0)
            self.progress.setValue(int(self._elapsed_done))

    def _finish_run(self) -> None:
        self.start_btn.setEnabled(not self._view_only and bool(self._volumes))
        self.seconds_combo.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.progress.setVisible(False)

    def _on_done(self, result) -> None:
        self._finish_run()
        if result is None:
            return
        self.show_result(result)
        # 피드백 코드로도 - 터미널에 띠, 오류 보고 파일에 한 줄, 창을 닫을 때 다시 (2026-12-09).
        feedback.note_codes(i18n.t("loadtest.band_title"), result.code_lines())

    def _on_failed(self, message: str) -> None:
        self._finish_run()
        self.note.setText(i18n.t("loadtest.end.error", message=message))

    def copy_code(self) -> None:
        text = "\n".join(edit.text() for edit in self.code_lines if edit.text())
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.copy_btn.setText(i18n.t("loadtest.copied"))

    def suggested_values(self) -> Dict[str, int]:
        """추천을 세기 창 칸으로 - 밤 추천은 주말 밤에도 (계정 안 동시가 밤 · 주말이 같은 칸이라)."""

        return loadtest.setting_values(self.result)

    def open_speed(self) -> None:
        from .speed_dialog import SpeedDialog

        dialog = SpeedDialog(self._data_dir, view_only=self._view_only, parent=self,
                             suggested=self.suggested_values())
        if dialog.exec_():
            self.speed_changed = True
            self._config = config_module.load_config(self._data_dir)
            self._show_picks(self.result)

    def done(self, result) -> None:  # noqa: D401 - Qt 이름
        # 도는 중에 닫으면 멈춘다 - 갈래 프로세스는 시험이 정리한다 (`LoadTest.run` 의 finally).
        if self._runner.is_running():
            self._runner.request_stop()
        super().done(result)
